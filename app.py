"""A small, server-rendered personal expense tracker."""
import calendar
import os
import secrets
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from flask import Flask, abort, flash, redirect, render_template, request, url_for
from flask_login import (
    LoginManager, UserMixin, current_user, login_required, login_user, logout_user,
)
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "login"
csrf = CSRFProtect()

# Shared by the form, table, and charts.
CATEGORIES = {
    "Food": ("#db854e", "utensils"),
    "Transport": ("#428b88", "bus"),
    "Shopping": ("#8e77bd", "shopping-bag"),
    "Housing": ("#839b56", "house"),
    "Utilities": ("#d6a844", "zap"),
    "Entertainment": ("#d77e9e", "clapperboard"),
    "Healthcare": ("#6b92cf", "heart-pulse"),
    "Education": ("#a58a6d", "graduation-cap"),
    "Personal Care": ("#b184a8", "sparkles"),
    "Travel": ("#4c98bf", "plane"),
    "Gifts and Donations": ("#b76e61", "gift"),
    "Miscellaneous": ("#90989d", "shapes"),
}


class User(db.Model, UserMixin):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)


class Expense(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    description = db.Column(db.String(100), nullable=False)
    amount_cents = db.Column(db.Integer, nullable=False)
    category = db.Column(db.String(50), nullable=False)
    spent_on = db.Column(db.Date, nullable=False, index=True)
    __table_args__ = (db.CheckConstraint("amount_cents > 0"),)


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (ValueError, TypeError):
        return None


def money(cents):
    """Format integer paise in Indian rupees, without binary floating point."""
    sign = "−" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    digits = str(whole)
    tail = digits[-3:]
    head = digits[:-3]
    while head:
        tail = head[-2:] + "," + tail
        head = head[:-2]
    return f"{sign}₹{tail}.{fraction:02d}"


def local_secret(instance_path):
    path = Path(instance_path) / "secret.key"
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(secrets.token_hex(32))
    except FileExistsError:
        pass
    return path.read_text(encoding="utf-8").strip()


def create_app(config=None):
    app = Flask(__name__)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    app.config.update(
        SQLALCHEMY_DATABASE_URI=os.environ.get("TRACKER_DATABASE_URI", "sqlite:///tracker.db"),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SECRET_KEY=os.environ.get("SECRET_KEY"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    if config:
        app.config.update(config)
    if not app.config["SECRET_KEY"]:
        app.config["SECRET_KEY"] = local_secret(app.instance_path)

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    app.jinja_env.filters["money"] = money
    app.jinja_env.globals.update(categories=CATEGORIES, today=lambda: date.today().isoformat())
    with app.app_context():
        db.create_all()
    register_routes(app)
    return app


def month_bounds(value):
    try:
        if len(value) != 7:
            raise ValueError
        start = date.fromisoformat(value + "-01")
        end = start.replace(day=calendar.monthrange(start.year, start.month)[1])
        return start, end
    except (ValueError, TypeError):
        abort(400, "Choose a valid month.")


def personal_expenses():
    return Expense.query.filter_by(user_id=current_user.id)


def owned_expense(expense_id):
    return personal_expenses().filter_by(id=expense_id).first_or_404()


def expense_values(form):
    description = form.get("description", "").strip()
    category = form.get("category", "")
    if not description or len(description) > 100:
        raise ValueError("Enter a description of 1–100 characters.")
    if category not in CATEGORIES:
        raise ValueError("Choose a valid category.")
    raw = form.get("amount", "").strip()
    try:
        if len(raw) > 16 or not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]{1,2})?|\.[0-9]{1,2})", raw):
            raise InvalidOperation
        amount = Decimal(raw)
        if not amount.is_finite() or not 0 < amount <= Decimal("10000000"):
            raise InvalidOperation
        cents = amount * 100
        if cents != cents.to_integral_value():
            raise InvalidOperation
    except InvalidOperation:
        raise ValueError("Enter an amount from ₹0.01 to ₹1,00,00,000 with up to two decimal places.") from None
    try:
        spent_on = date.fromisoformat(form.get("spent_on", ""))
        if spent_on > date.today():
            raise ValueError
    except ValueError:
        raise ValueError("Choose a valid date no later than today.") from None
    return dict(description=description, category=category, amount_cents=int(cents), spent_on=spent_on)


def register_routes(app):
    @app.get("/")
    @login_required
    def index():
        month = request.args.get("month") or date.today().strftime("%Y-%m")
        start, end = month_bounds(month)
        rows = personal_expenses().filter(Expense.spent_on.between(start, end)).order_by(
            Expense.spent_on.desc(), Expense.id.desc()
        ).all()
        totals = defaultdict(int)
        weeks = [0] * ((end.day + 6) // 7)
        for row in rows:
            totals[row.category] += row.amount_cents
            weeks[(row.spent_on.day - 1) // 7] += row.amount_cents
        total = sum(totals.values())
        peak = max(weeks) or 1
        bars = [
            dict(label=f"{i * 7 + 1}–{min((i + 1) * 7, end.day)}", amount=amount, height=round(amount / peak * 100, 2))
            for i, amount in enumerate(weeks)
        ]
        breakdown = []
        angle = 0.0
        gradient = []
        for category, amount in sorted(totals.items(), key=lambda item: -item[1]):
            color = CATEGORIES.get(category, ("#90989d", "shapes"))[0]
            next_angle = angle + 100 * amount / total
            gradient.append(f"{color} {angle:.4f}% {next_angle:.4f}%")
            breakdown.append(dict(name=category, amount=amount, percent=round(100 * amount / total), color=color))
            angle = next_angle
        return render_template(
            "home.html", month=month, month_label=start.strftime("%B %Y"),
            total=total, count=len(rows), average=(total + len(rows)//2)//len(rows) if rows else 0,
            breakdown=breakdown, gradient=", ".join(gradient), bars=bars, expenses=rows[:6],
        )

    @app.get("/expenses")
    @login_required
    def expenses():
        query = personal_expenses()
        search = request.args.get("q", "").strip()[:100]
        category = request.args.get("category", "")
        month = request.args.get("month", "")
        if search:
            query = query.filter(Expense.description.contains(search, autoescape=True))
        if category in CATEGORIES:
            query = query.filter_by(category=category)
        else:
            category = ""
        if month:
            start, end = month_bounds(month)
            query = query.filter(Expense.spent_on.between(start, end))
        total = query.with_entities(func.coalesce(func.sum(Expense.amount_cents), 0)).scalar()
        page = query.order_by(Expense.spent_on.desc(), Expense.id.desc()).paginate(
            page=max(1, request.args.get("page", 1, type=int)), per_page=15, error_out=False
        )
        return render_template("expenses.html", expenses=page.items, page=page, search=search,
                               category=category, month=month, total=total)

    @app.route("/expense", methods=["GET", "POST"])
    @login_required
    def add_expense():
        if request.method == "POST":
            try:
                values = expense_values(request.form)
            except ValueError as error:
                return render_template("update.html", title="Add expense", values=request.form, error=str(error)), 400
            db.session.add(Expense(user_id=current_user.id, **values))
            db.session.commit()
            flash("Expense added.", "success")
            return redirect(url_for("index", month=values["spent_on"].strftime("%Y-%m")))
        return render_template("update.html", title="Add expense", values={"spent_on": date.today().isoformat()})

    @app.route("/update/<int:index>", methods=["GET", "POST"])
    @login_required
    def update(index):
        expense = owned_expense(index)
        values = {"description": expense.description, "amount": f"{Decimal(expense.amount_cents)/100:.2f}",
                  "category": expense.category, "spent_on": expense.spent_on.isoformat()}
        if request.method == "POST":
            try:
                for key, value in expense_values(request.form).items():
                    setattr(expense, key, value)
            except ValueError as error:
                return render_template("update.html", title="Edit expense", values=request.form, error=str(error)), 400
            db.session.commit()
            flash("Expense updated.", "success")
            return redirect(url_for("expenses"))
        return render_template("update.html", title="Edit expense", values=values)

    @app.post("/delete/<int:index>")
    @login_required
    def delete(index):
        db.session.delete(owned_expense(index))
        db.session.commit()
        flash("Expense deleted.", "success")
        return redirect(url_for("expenses"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("index"))
        error = None
        username = ""
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            user = User.query.filter_by(username=username).first()
            if user and check_password_hash(user.password, password):
                login_user(user)
                return redirect(url_for("index"))
            error = "Incorrect username or password."
        return render_template("login.html", error=error, username=username)

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("index"))
        error = None
        username = ""
        if request.method == "POST":
            username = request.form.get("username", "").strip()
            password = request.form.get("password", "")
            if not 4 <= len(username) <= 80:
                error = "Use a username of 4–80 characters."
            elif not 8 <= len(password) <= 128:
                error = "Use a password of 8–128 characters."
            elif password != request.form.get("confirm_password"):
                error = "Passwords do not match."
            else:
                db.session.add(User(username=username, password=generate_password_hash(password)))
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    error = "That username is already taken."
                else:
                    flash("Account created. Sign in to get started.", "success")
                    return redirect(url_for("login"))
        return render_template("register.html", error=error, username=username)

    @app.post("/logout")
    @login_required
    def logout():
        logout_user()
        return redirect(url_for("login"))


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=8000)
