"""Safe, import-oriented financial data parsing and classification.

All money is represented with Decimal. Imports must be reviewed before posting;
no generative model is allowed to compute balances or silently invent transactions.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path

CENT = Decimal("0.01")
MAX_ROWS = 10000
CATEGORY_TYPE = {
    "Subscriptions": "expense", "Gifts & Donations": "expense",
    "Household": "expense", "Pets": "expense", "Fitness": "expense",
    "Insurance": "expense", "Home Maintenance": "expense",
    "Food": "expense", "Groceries": "expense", "Transport": "expense",
    "Shopping": "expense", "Entertainment": "expense",
    "Education": "expense", "Healthcare": "expense",
    "Housing": "expense", "Utilities": "expense",
    "Technology": "expense", "Travel": "expense",
    "Fees": "expense", "Other Expenses": "expense",
    "Income": "income", "Refund": "refund",
    "Transfer": "transfer", "Loan Repayment": "debt",
    "Loan Received": "liability", "Investment": "investment",
    "Cash Withdrawal": "transfer", "Unclassified": "unknown",
}
RULES = (
    (r"\bzomato\b|\bswiggy\b|\brestaurant\b|\bcafe\b", "Food"),
    (r"\bblinkit\b|\bzepto\b|\bbigbasket\b|\bgrocery\b", "Groceries"),
    (r"\buber\b|\bola\b|\bmetro\b|\bpetrol\b|\bfuel\b", "Transport"),
    (r"\bnetflix\b|\bspotify\b|\bcinema\b|\bhotstar\b", "Entertainment"),
    (r"\birctc\b|\bairlines?\b|\bhotel\b", "Travel"),
    (r"\bopenai\b|\bgithub\b|\baws\b|\bcloud\b", "Technology"),
    (r"\btuition\b|\bcourse\b|\buniversity\b", "Education"),
    (r"\bpharmacy\b|\bhospital\b|\bmedical\b", "Healthcare"),
    (r"\belectricity\b|\bbroadband\b|\bmobile recharge\b", "Utilities"),
    (r"\brent\b|\bmaintenance\b", "Housing"),
    (r"\batm\b|\bcash withdrawal\b", "Cash Withdrawal"),
    (r"\bmutual fund\b|\bsip\b|\binvestment\b", "Investment"),
    (r"\bemi\b|\bloan repayment\b|\bwhizdm\b|\bslice\b", "Loan Repayment"),
    (r"\binterest charged\b|\bbank charges?\b|\bservice fee\b", "Fees"),
)
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d/%m/%y",
                "%d-%m-%y", "%Y/%m/%d", "%d %b %Y", "%d %B %Y")
ALIASES = {
    "date": ("date", "transaction date", "txn date", "value date", "posted date"),
    "description": ("description", "narration", "particulars", "details",
                    "transaction details", "remarks", "merchant", "payee"),
    "amount": ("amount", "transaction amount", "txn amount", "value"),
    "debit": ("debit", "withdrawal", "withdrawals", "withdrawal amt",
              "debit amount", "paid out"),
    "credit": ("credit", "deposit", "deposits", "deposit amt",
               "credit amount", "paid in"),
    "direction": ("type", "direction", "dr/cr", "transaction type"),
    "balance": ("balance", "closing balance", "available balance"),
    "reference": ("reference", "ref no", "reference no", "txn id",
                  "transaction id", "utr", "rrn"),
}


class ImportErrorDetail(ValueError):
    """A user-correctable import error, without exposing sensitive file contents."""


def money(value):
    if value is None or str(value).strip() in ("", "-", "--"):
        return None
    if isinstance(value, bool):
        raise ImportErrorDetail("Invalid amount")
    raw = str(value).replace(",", "").replace("₹", "").replace("INR", "").strip()
    neg = raw.startswith("(") and raw.endswith(")")
    raw = raw.strip("() ").replace("+", "")
    try:
        result = Decimal(raw).quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ImportErrorDetail("Invalid numeric amount") from exc
    if not result.is_finite():
        raise ImportErrorDetail("Non-finite amount")
    return -result if neg else result


def parse_date(value):
    if isinstance(value, datetime):
        return value.date().isoformat()
    if hasattr(value, "isoformat") and not isinstance(value, str):
        return value.isoformat()[:10]
    value = str(value or "").strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date().isoformat()
    except ValueError as exc:
        raise ImportErrorDetail("Unrecognized transaction date") from exc


def norm(value):
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


def normalize_row(raw):
    if not isinstance(raw, dict):
        raise ImportErrorDetail("Each transaction must be an object or a table row")
    fields = {norm(k).replace("_", " "): v for k, v in raw.items()}
    def get(key):
        for alias in ALIASES[key]:
            if alias in fields:
                return fields[alias]
        return None

    date = parse_date(get("date"))
    description = re.sub(r"\s+", " ", str(get("description") or "")).strip()
    if not description:
        raise ImportErrorDetail("Missing transaction description")
    debit, credit = money(get("debit")), money(get("credit"))
    if debit is not None and debit < 0 or credit is not None and credit < 0:
        raise ImportErrorDetail("Debit and credit columns must be non-negative")
    if debit and credit:
        raise ImportErrorDetail("Both debit and credit are populated")
    amount = debit if debit else credit
    direction = "DEBIT" if debit else "CREDIT"
    if amount is None or amount == 0:
        amount = money(get("amount"))
        if amount is None or amount == 0:
            raise ImportErrorDetail("Missing or zero transaction amount")
        indicator = norm(get("direction"))
        if indicator in ("debit", "dr", "withdrawal", "out", "expense", "paid"):
            direction = "DEBIT"
        elif indicator in ("credit", "cr", "deposit", "in", "income", "received"):
            direction = "CREDIT"
        elif amount < 0:
            direction = "DEBIT"
        else:
            raise ImportErrorDetail("Amount-only rows require a Debit/Credit type")
    amount = abs(amount)
    balance = money(get("balance"))
    reference = str(get("reference") or "").strip()[:120]
    category = str(raw.get("category") or "").strip()
    category = {"Transportation": "Transport", "Food & Dining": "Food",
                "Bills & Utilities": "Utilities"}.get(category, category)
    supplied = category if raw.get("_expense_export") is True and direction == "DEBIT" and CATEGORY_TYPE.get(category) == "expense" else None
    return {"source_category": supplied, "date": date, "description": description[:500],
            "amount": str(amount), "direction": direction,
            "balance": str(balance) if balance is not None else None,
            "reference": reference}


def parse_rows(rows):
    result, errors = [], []
    for i, row in enumerate(rows, start=1):
        if i > MAX_ROWS:
            raise ImportErrorDetail("File exceeds maximum of 10,000 transactions")
        try:
            result.append(normalize_row(row))
        except (ImportErrorDetail, TypeError, ValueError) as exc:
            errors.append({"row": i, "error": str(exc)})
    if not result:
        raise ImportErrorDetail("No usable transactions; check dates and column headers")
    return result, errors


def _csv_rows(text):
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return list(csv.DictReader(io.StringIO(text), dialect=dialect))


def _text_rows(text):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise ImportErrorDetail("Empty text file")
    if any(sep in lines[0] for sep in (",", "\t", ";")):
        return _csv_rows(text)
    # A pipe-delimited file with an actual header can be parsed as a table.
    # Without a header, parse each row by fixed positional columns.
    if "|" in lines[0] and not re.match(r"^\d{4}-\d{2}-\d{2}\s*\|", lines[0]):
        return _csv_rows(text)
    # Strict format: YYYY-MM-DD | narration | debit | credit [| balance].
    rows = []
    for line in lines:
        parts = [x.strip() for x in line.split("|")]
        if len(parts) >= 4:
            rows.append({"date": parts[0], "description": parts[1],
                         "debit": parts[2], "credit": parts[3],
                         "balance": parts[4] if len(parts) > 4 else None})
    return rows


def _pdf_rows(contents, password):
    try:
        import fitz
    except ImportError as exc:
        raise ImportErrorDetail("PDF support requires PyMuPDF") from exc
    try:
        doc = fitz.open(stream=contents, filetype="pdf")
    except Exception as exc:
        raise ImportErrorDetail("Cannot read PDF") from exc
    try:
        if doc.needs_pass and not doc.authenticate(password or ""):
            raise ImportErrorDetail("Incorrect or missing PDF password")
        text = "\n".join(page.get_text(sort=True) for page in doc)
    finally:
        doc.close()
    if not text.strip():
        raise ImportErrorDetail("Scanned PDF: OCR is not enabled; export a text-based statement")
    # Bank-specific PDF layouts vary. Only strict pipe-separated rows are accepted;
    # never guess amounts or debit/credit columns from arbitrary PDF layout.
    rows = _text_rows(text)
    if not rows:
        raise ImportErrorDetail(
            "Unsupported PDF table layout. Export CSV or use pipe-separated TXT")
    return rows


def read_transactions(filename, contents, password=None):
    if len(contents) > 10 * 1024 * 1024:
        raise ImportErrorDetail("Maximum upload size is 10 MB")
    suffix = Path(filename or "").suffix.lower()
    if suffix in (".csv", ".txt"):
        try:
            txt = contents.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise ImportErrorDetail("Use UTF-8 encoded files")
        rows = _csv_rows(txt) if suffix == ".csv" else _text_rows(txt)
    elif suffix == ".json":
        try:
            data = json.loads(contents.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            raise ImportErrorDetail("Invalid JSON")
        if isinstance(data, dict) and str(data.get("currency", "INR")).upper() != "INR":
            raise ImportErrorDetail("Only INR imports are currently supported")
        if isinstance(data, dict) and "transactions" not in data and isinstance(data.get("expenses"), list):
            rows = []
            for item in data["expenses"]:
                if isinstance(item, dict):
                    item = dict(item)
                    if not any(k in item for k in ("type", "direction", "debit", "credit")):
                        item["type"] = "expense"
                    item["_expense_export"] = True
                rows.append(item)
        else:
            rows = data.get("transactions") if isinstance(data, dict) else data
        if not isinstance(rows, list):
            raise ImportErrorDetail("JSON must be a list or contain a transactions or expenses list")
    elif suffix == ".xlsx":
        try:
            import openpyxl
            workbook = openpyxl.load_workbook(io.BytesIO(contents),
                                              read_only=True, data_only=True)
            try:
                sheet = workbook.active
                data = sheet.iter_rows(values_only=True)
                headers = [str(x or "") for x in next(data)]
                rows = [dict(zip(headers, row)) for row in data]
            finally:
                workbook.close()
        except (ValueError, TypeError, StopIteration) as exc:
            raise ImportErrorDetail("Could not read Excel sheet") from exc
    elif suffix == ".pdf":
        rows = _pdf_rows(contents, password)
    else:
        raise ImportErrorDetail("Supported formats: CSV, JSON, TXT, XLSX, PDF")
    return parse_rows(rows)


def merchant_key(description):
    text = norm(description)
    text = re.sub(r"\b(upi|imps|neft|rtgs|pos|payment|txn|transaction)\b", " ", text)
    text = re.sub(r"\b\d{5,}\b", " ", text)
    return re.sub(r"[^a-z0-9]+", " ", text).strip()[:120]


def classify(description, direction, corrections=None):
    text = norm(description)
    key = merchant_key(description)
    corrections = corrections or {}
    if key and key in corrections:
        category = corrections[key]
        return category, CATEGORY_TYPE.get(category, "unknown"), 1.0, "user_rule"
    if direction == "CREDIT":
        if re.search(r"\brefund\b|\breversal\b|\bchargeback\b", text):
            return "Refund", "refund", .96, "rule"
        if re.search(r"\bloan disburse\b|\bloan received\b", text):
            return "Loan Received", "liability", .93, "rule"
        if re.search(r"\bsalary\b|\bpayroll\b|\binterest received\b", text):
            return "Income", "income", .94, "rule"
        return "Unclassified", "unknown", 0.0, "review"
    if re.search(r"\b(self transfer|own account|to self)\b", text):
        return "Transfer", "transfer", .9, "rule"
    for pattern, category in RULES:
        if re.search(pattern, text):
            # Payment intermediaries are not reliably the underlying purchase.
            return category, CATEGORY_TYPE[category], .85, "rule"
    if re.search(r"\bamazon pay\b|\bpaytm wallet\b", text):
        return "Unclassified", "unknown", 0.0, "review"
    return "Unclassified", "unknown", 0.0, "review"


def fingerprint(row, account_label, occurrence=1):
    data = "|".join((norm(account_label), row["date"], row["direction"],
                     row["amount"], norm(row["description"]),
                     row.get("reference") or "", str(occurrence)))
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def enrich(rows, account_label, corrections=None):
    counts = Counter()
    result = []
    for row in rows:
        base = (row["date"], row["direction"], row["amount"],
                norm(row["description"]), row.get("reference") or "")
        counts[base] += 1
        category, tx_type, confidence, source = classify(
            row["description"], row["direction"], corrections)
        result.append({**row, "fingerprint": fingerprint(
            row, account_label, counts[base]),
            "category": category, "transaction_type": tx_type,
            "confidence": confidence, "classification_source": source})
    return result


def report(rows):
    debit = sum((Decimal(r["amount"]) for r in rows
                 if r["direction"] == "DEBIT"), Decimal("0"))
    credit = sum((Decimal(r["amount"]) for r in rows
                  if r["direction"] == "CREDIT"), Decimal("0"))
    expenses = sum((Decimal(r["amount"]) for r in rows if
                    r["direction"] == "DEBIT" and
                    r.get("transaction_type") == "expense"), Decimal("0"))
    return {"total_debit": str(debit.quantize(CENT)),
            "total_credit": str(credit.quantize(CENT)),
            "classified_expenses": str(expenses.quantize(CENT)),
            "unclassified": sum(r["transaction_type"] == "unknown" for r in rows),
            "count": len(rows)}


def reconcile_balances(rows):
    """Check adjacent ledger balances when a consecutive account export has balances.

    Skipped rows, multi-account statements and bank-specific balance semantics
    can make a mismatch inconclusive; these are review warnings, not corrections.
    Both chronological and reverse chronological file ordering are supported.
    """
    if len(rows) < 2:
        return {"checked": 0, "mismatches": []}
    ascending = rows[0]["date"] <= rows[-1]["date"]
    checked, mismatches = 0, []
    for index in range(1, len(rows)):
        previous, current = rows[index - 1], rows[index]
        if previous.get("balance") is None or current.get("balance") is None:
            continue
        prev_balance = Decimal(previous["balance"])
        curr_balance = Decimal(current["balance"])
        transaction = current if ascending else previous
        movement = Decimal(transaction["amount"])
        if transaction["direction"] == "DEBIT":
            movement = -movement
        observed = curr_balance - prev_balance
        expected = movement if ascending else -movement
        checked += 1
        if abs(observed - expected) > CENT:
            mismatches.append(index + 1)
    return {"checked": checked, "mismatches": mismatches}
