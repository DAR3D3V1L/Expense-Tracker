"""Expense Tracker: legacy expense CRUD plus financial statement intelligence.

Uploads are staged for review, never silently inserted as expenses.
Existing legacy expenses without a user_id remain private/unassigned.
"""
import hashlib
import os
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from statistics import median

from flask import Flask, flash, redirect, render_template, request, url_for, abort
from flask_login import LoginManager, UserMixin, current_user, login_required, login_user, logout_user
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import FlaskForm, CSRFProtect
from sqlalchemy import inspect, text
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename
from wtforms import PasswordField, StringField, SubmitField
from wtforms.validators import EqualTo, InputRequired, Length

from finance_core import (CATEGORY_TYPE, ImportErrorDetail, enrich, merchant_key,
                          money, read_transactions, report, reconcile_balances)
from finance_rag import smart_classify

app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SECRET_KEY") or os.urandom(32),
    SQLALCHEMY_DATABASE_URI=os.environ.get("DATABASE_URL", "sqlite:///expenses.db"),
    SQLALCHEMY_TRACK_MODIFICATIONS=False,
    MAX_CONTENT_LENGTH=10 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE") == "1",
)
db = SQLAlchemy(app)
csrf = CSRFProtect(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"

MONEY = db.Numeric(16, 2, asdecimal=True)


class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)


class Expense(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    description = db.Column(db.String(100), nullable=False)
    amount = db.Column(db.Float, nullable=False)
    category = db.Column(db.String(50), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.now)
    # Existing unowned records are intentionally not assigned to an arbitrary user.
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=True, index=True)


class ImportBatch(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    filename = db.Column(db.String(255), nullable=False)
    account_label = db.Column(db.String(100), nullable=False)
    file_digest = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(20), default="pending", nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class BankTransaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    batch_id = db.Column(db.Integer, db.ForeignKey("import_batch.id"), nullable=False, index=True)
    account_label = db.Column(db.String(100), nullable=False)
    fingerprint = db.Column(db.String(64), nullable=False)
    date = db.Column(db.Date, nullable=False)
    description = db.Column(db.String(500), nullable=False)
    amount = db.Column(db.Numeric(16, 2), nullable=False)
    direction = db.Column(db.String(6), nullable=False)
    balance = db.Column(db.Numeric(16, 2), nullable=True)
    reference = db.Column(db.String(120), nullable=False, default="")
    category = db.Column(db.String(50), nullable=False, default="Unclassified")
    transaction_type = db.Column(db.String(25), nullable=False, default="unknown")
    confidence = db.Column(db.Float, nullable=False, default=0)
    classification_source = db.Column(db.String(32), nullable=False, default="review")
    __table_args__ = (db.UniqueConstraint("user_id", "fingerprint",
                                           name="uq_user_transaction_fingerprint"),)


class MerchantCorrection(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    merchant_key = db.Column(db.String(120), nullable=False)
    category = db.Column(db.String(50), nullable=False)
    __table_args__ = (db.UniqueConstraint("user_id", "merchant_key",
                                           name="uq_user_merchant_rule"),)


class Budget(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    category = db.Column(db.String(50), nullable=False)
    monthly_limit = db.Column(db.Numeric(16, 2), nullable=False)
    __table_args__ = (db.UniqueConstraint("user_id", "category",
                                           name="uq_user_category_budget"),)


class LoginForm(FlaskForm):
    username = StringField("Username", validators=[InputRequired(), Length(min=4, max=150)])
    password = PasswordField("Password", validators=[InputRequired(), Length(min=6, max=150)])
    submit = SubmitField("Login")


class RegisterForm(FlaskForm):
    username = StringField("Username", validators=[InputRequired(), Length(min=4, max=150)])
    password = PasswordField("Password", validators=[InputRequired(), Length(min=6, max=150)])
    confirm_password = PasswordField("Confirm Password",
                                     validators=[InputRequired(), EqualTo("password")])
    submit = SubmitField("Register")


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None


def _amount(value):
    try:
        result = money(value)
    except ImportErrorDetail:
        result = None
    if result is None or result <= 0 or result > Decimal("999999999999.99"):
        raise ValueError("Enter a valid positive amount.")
    return result


def owned_expense(id):
    return Expense.query.filter_by(id=id, user_id=current_user.id).first_or_404()


def owned_transaction(id):
    return BankTransaction.query.filter_by(id=id, user_id=current_user.id).first_or_404()


def confirmed_query():
    return (BankTransaction.query.join(ImportBatch).filter(
        BankTransaction.user_id == current_user.id,
        ImportBatch.status == "confirmed"))


def _corrections():
    return {m.merchant_key: m.category for m in
            MerchantCorrection.query.filter_by(user_id=current_user.id).all()}


def _train_examples():
    # User corrections are user-scoped; imported narration never crosses accounts.
    corrections = MerchantCorrection.query.filter_by(user_id=current_user.id).all()
    return [(r.merchant_key, r.category) for r in corrections]


@app.route("/")
@login_required
def index():
    expenses = Expense.query.filter_by(user_id=current_user.id).order_by(
        Expense.created_at.desc()).all()
    return render_template("home.html", exp=expenses)


@app.route("/expense", methods=["POST"])
@login_required
def add_expense():
    description = (request.form.get("description") or "").strip()
    category = (request.form.get("category") or "").strip()
    try:
        amount = _amount(request.form.get("amount"))
        if not description or len(description) > 100 or len(category) > 50:
            raise ValueError("Description/category is missing or too long.")
    except ValueError as exc:
        flash(str(exc), "negative")
        return redirect(url_for("index"))
    db.session.add(Expense(description=description, amount=float(amount),
                           category=category, user_id=current_user.id))
    db.session.commit()
    return redirect(url_for("index"))


@app.route("/update/<int:index>", methods=["GET", "POST"])
@login_required
def update(index):
    exp = owned_expense(index)
    if request.method == "POST":
        description = (request.form.get("description") or "").strip()
        category = (request.form.get("category") or "").strip()
        try:
            amount = _amount(request.form.get("amount"))
            if not description or len(description) > 100 or len(category) > 50:
                raise ValueError("Description/category is missing or too long.")
        except ValueError as exc:
            flash(str(exc), "negative")
            return redirect(url_for("update", index=index))
        exp.description, exp.amount, exp.category = description, float(amount), category
        db.session.commit()
        return redirect(url_for("index"))
    return render_template("update.html", exp=exp)


@app.route("/delete/<int:index>", methods=["POST"])
@login_required
def delete(index):
    db.session.delete(owned_expense(index))
    db.session.commit()
    return redirect(url_for("index"))


@app.route("/imports", methods=["GET", "POST"])
@login_required
def imports():
    if request.method == "POST":
        file = request.files.get("file")
        account_label = (request.form.get("account_label") or "").strip()[:100]
        if not file or not file.filename or not account_label:
            flash("Choose a file and account label.", "negative")
            return redirect(url_for("imports"))
        content = file.read()
        try:
            rows, errors = read_transactions(file.filename, content,
                                             request.form.get("pdf_password"))
        except ImportErrorDetail as exc:
            flash(str(exc), "negative")
            return redirect(url_for("imports"))
        balance_check = reconcile_balances(rows)
        # A digest does not store the raw financial document or its password.
        digest = hashlib.sha256(content).hexdigest()
        batch = ImportBatch(user_id=current_user.id,
                            filename=secure_filename(file.filename)[:255],
                            account_label=account_label, file_digest=digest)
        db.session.add(batch)
        db.session.flush()
        corrections, examples = _corrections(), _train_examples()
        staged = enrich(rows, account_label, corrections)
        seen_in_batch = set()
        duplicates = 0
        for row in staged:
            fingerprint = row["fingerprint"]
            existing = BankTransaction.query.filter_by(
                user_id=current_user.id, fingerprint=fingerprint).first()
            if fingerprint in seen_in_batch or existing:
                duplicates += 1
                continue
            seen_in_batch.add(fingerprint)
            category, tx_type, confidence, source = smart_classify(
                row["description"], row["direction"], corrections, examples)
            if row.get("source_category"):
                category, tx_type, confidence, source = row["source_category"], "expense", 1.0, "imported_category"
            db.session.add(BankTransaction(
                user_id=current_user.id, batch_id=batch.id,
                account_label=account_label, fingerprint=fingerprint,
                date=date.fromisoformat(row["date"]), description=row["description"],
                amount=Decimal(row["amount"]), direction=row["direction"],
                balance=Decimal(row["balance"]) if row["balance"] is not None else None,
                reference=row["reference"], category=category,
                transaction_type=tx_type, confidence=confidence,
                classification_source=source))
        db.session.commit()
        flash(f"Staged {len(seen_in_batch)} rows; {duplicates} duplicates and "
              f"{len(errors)} invalid rows skipped. Balance checks: "
              f"{balance_check['checked']} adjacent entries checked, "
              f"{len(balance_check['mismatches'])} possible mismatches. "
              "Review before confirming.", "info")
        return redirect(url_for("view_batch", batch_id=batch.id))
    batches = ImportBatch.query.filter_by(user_id=current_user.id).order_by(
        ImportBatch.created_at.desc()).limit(30).all()
    return render_template("imports.html", batches=batches)


@app.route("/imports/<int:batch_id>")
@login_required
def view_batch(batch_id):
    batch = ImportBatch.query.filter_by(
        id=batch_id, user_id=current_user.id).first_or_404()
    rows = BankTransaction.query.filter_by(
        user_id=current_user.id, batch_id=batch.id).order_by(BankTransaction.id).all()
    summary = report([{"amount": str(tx.amount), "direction": tx.direction,
                       "transaction_type": tx.transaction_type} for tx in rows])
    return render_template("import_review.html", batch=batch, rows=rows,
                           summary=summary, categories=CATEGORY_TYPE)


@app.route("/imports/<int:batch_id>/confirm", methods=["POST"])
@login_required
def confirm_batch(batch_id):
    batch = ImportBatch.query.filter_by(
        id=batch_id, user_id=current_user.id).first_or_404()
    if batch.status != "pending":
        abort(409)
    batch.status = "confirmed"
    db.session.commit()
    return redirect(url_for("dashboard"))


@app.route("/imports/<int:batch_id>/discard", methods=["POST"])
@login_required
def discard_batch(batch_id):
    batch = ImportBatch.query.filter_by(
        id=batch_id, user_id=current_user.id).first_or_404()
    if batch.status != "pending":
        abort(409)
    BankTransaction.query.filter_by(user_id=current_user.id,
                                    batch_id=batch.id).delete()
    db.session.delete(batch)
    db.session.commit()
    return redirect(url_for("imports"))


@app.route("/transactions/<int:transaction_id>/category", methods=["POST"])
@login_required
def correct_transaction(transaction_id):
    transaction = owned_transaction(transaction_id)
    category = request.form.get("category")
    if category not in CATEGORY_TYPE:
        abort(400)
    if transaction.direction == "CREDIT" and CATEGORY_TYPE[category] == "expense":
        flash("Check direction: a credit is not a debit expense.", "negative")
        return redirect(url_for("view_batch", batch_id=transaction.batch_id))
    transaction.category = category
    transaction.transaction_type = CATEGORY_TYPE[category]
    transaction.confidence = 1.0
    transaction.classification_source = "user_review"
    if request.form.get("remember") == "yes":
        key = merchant_key(transaction.description)
        if key:
            correction = MerchantCorrection.query.filter_by(
                user_id=current_user.id, merchant_key=key).first()
            if correction:
                correction.category = category
            else:
                db.session.add(MerchantCorrection(
                    user_id=current_user.id, merchant_key=key, category=category))
    db.session.commit()
    return redirect(url_for("view_batch", batch_id=transaction.batch_id))


def dashboard_data():
    transactions = confirmed_query().order_by(BankTransaction.date).all()
    rows = [{"amount": str(t.amount), "direction": t.direction,
             "transaction_type": t.transaction_type} for t in transactions]
    summary = report(rows) if rows else {
        "total_debit": "0.00", "total_credit": "0.00",
        "classified_expenses": "0.00", "unclassified": 0, "count": 0}
    now = date.today()
    current_month = [t for t in transactions if (
        t.date.year == now.year and t.date.month == now.month)]
    category_totals = defaultdict(Decimal)
    monthly_expenses = defaultdict(Decimal)
    merchant_months = defaultdict(set)
    for t in transactions:
        if t.direction == "DEBIT" and t.transaction_type == "expense":
            category_totals[t.category] += t.amount
            monthly_expenses[t.date.strftime("%Y-%m")] += t.amount
        key = merchant_key(t.description)
        if key and t.direction == "DEBIT":
            merchant_months[key].add(t.date.strftime("%Y-%m"))
    recurring = [k for k, months in merchant_months.items()
                 if len(months) >= 2]
    spending = [float(t.amount) for t in transactions if
                t.transaction_type == "expense" and t.direction == "DEBIT"]
    typical = median(spending) if len(spending) >= 5 else 0
    anomalies = [t for t in transactions if t.transaction_type == "expense"
                 and typical > 0 and float(t.amount) > max(1000, typical * 3)]
    budgets = Budget.query.filter_by(user_id=current_user.id).all()
    used = defaultdict(Decimal)
    for t in current_month:
        if t.transaction_type == "expense" and t.direction == "DEBIT":
            used[t.category] += t.amount
    budget_status = [
        {"category": b.category, "limit": b.monthly_limit,
         "used": used[b.category], "remaining": b.monthly_limit - used[b.category]}
        for b in budgets]
    days = max(now.day, 1)
    forecast = (sum(used.values(), Decimal(0)) * Decimal(now.day and 30 or 30)
                / Decimal(days)).quantize(Decimal(".01"))
    return dict(summary=summary, category_totals=dict(category_totals),
                monthly_expenses=dict(sorted(monthly_expenses.items())),
                recurring=recurring, anomalies=anomalies[-10:],
                budgets=budget_status, monthly_forecast=forecast,
                recent=list(reversed(transactions[-25:])))


@app.route("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html", **dashboard_data())


@app.route("/budgets", methods=["POST"])
@login_required
def set_budget():
    category = request.form.get("category")
    if category not in CATEGORY_TYPE or CATEGORY_TYPE[category] != "expense":
        abort(400)
    try:
        amount = _amount(request.form.get("amount"))
    except ValueError as exc:
        flash(str(exc), "negative")
        return redirect(url_for("dashboard"))
    budget = Budget.query.filter_by(user_id=current_user.id, category=category).first()
    if budget:
        budget.monthly_limit = amount
    else:
        db.session.add(Budget(user_id=current_user.id, category=category,
                              monthly_limit=amount))
    db.session.commit()
    return redirect(url_for("dashboard"))


@app.route("/assistant", methods=["GET", "POST"])
@login_required
def assistant():
    """Grounded, deterministic finance Q&A: no model-generated SQL or totals."""
    answer = None
    question = (request.form.get("question") or "").strip().lower()
    if request.method == "POST":
        transactions = confirmed_query().all()
        summary = report([{"amount": str(t.amount), "direction": t.direction,
                           "transaction_type": t.transaction_type}
                          for t in transactions]) if transactions else {
            "total_debit": "0.00", "total_credit": "0.00",
            "classified_expenses": "0.00", "unclassified": 0}
        if "credit" in question or "received" in question:
            answer = f"Total credited: ₹{summary['total_credit']}."
        elif "debit" in question or "outgoing" in question:
            answer = f"Total debited: ₹{summary['total_debit']}."
        elif "food" in question:
            amt = sum((t.amount for t in transactions if
                      t.category == "Food" and t.direction == "DEBIT"),
                      Decimal(0))
            answer = f"Food payments categorized so far: ₹{amt:.2f}."
        elif "expense" in question or "spent" in question:
            answer = (f"Verified categorized expenses: ₹{summary['classified_expenses']}."
                      f" {summary['unclassified']} transactions still need review.")
        else:
            answer = ("Try asking: total debited, total credited, food spending, "
                      "or classified expenses. Answers are based on confirmed imports.")
    return render_template("assistant.html", question=question, answer=answer)


@app.route("/register", methods=["GET", "POST"])
def register():
    form = RegisterForm()
    if form.validate_on_submit():
        if User.query.filter_by(username=form.username.data).first():
            flash("Username already exists.", "negative")
        else:
            db.session.add(User(username=form.username.data,
                                password=generate_password_hash(form.password.data)))
            db.session.commit()
            flash("Account created!", "success")
            return redirect(url_for("login"))
    return render_template("register.html", form=form)


@app.route("/login", methods=["GET", "POST"])
def login():
    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()
        if user and check_password_hash(user.password, form.password.data):
            login_user(user)
            return redirect(url_for("index"))
        flash("Login failed. Check your username and password.", "negative")
    return render_template("login.html", form=form)


@app.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    return redirect(url_for("login"))


def initialize_database():
    """Small safe compatibility migration for the old single-file SQLite app.

    Future deployments should use Alembic/Flask-Migrate for schema upgrades.
    """
    with app.app_context():
        db.create_all()
        inspector = inspect(db.engine)
        if "expense" in inspector.get_table_names():
            columns = {col["name"] for col in inspector.get_columns("expense")}
            if "user_id" not in columns:
                with db.engine.begin() as connection:
                    connection.execute(text("ALTER TABLE expense ADD COLUMN user_id INTEGER"))
        # Legacy expenses with NULL ownership must stay inaccessible.


initialize_database()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG") == "1", port=8000)
