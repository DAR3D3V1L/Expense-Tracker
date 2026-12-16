import json
from decimal import Decimal
from io import BytesIO
import pytest

from finance_core import (ImportErrorDetail, classify, enrich, money,
                          normalize_row, read_transactions, report)
from finance_rag import smart_classify, retrieve, redact


def test_money_is_decimal_and_handles_commas():
    assert money("₹1,234.56") == Decimal("1234.56")
    assert money("(12.34)") == Decimal("-12.34")
    with pytest.raises(ImportErrorDetail):
        money("NaN")


def test_normalize_debit_credit_not_guess_income():
    row = normalize_row({"Date": "16/12/2026", "Narration": "UPI/ARYAN",
                         "Withdrawal": "500", "Deposit": ""})
    assert row["date"] == "2026-12-16"
    assert row["direction"] == "DEBIT"
    assert row["amount"] == "500.00"
    assert classify("UPI/ARYAN", "DEBIT")[1] == "unknown"
    assert classify("Some incoming UPI", "CREDIT")[1] == "unknown"


def test_csv_json_txt_compatible_and_invalid_rows_reported():
    csv_data = (b"Date,Narration,Debit,Credit\n"
                b"2026-12-16,ZOMATO,303.99,\n"
                b"2026-12-15,SALARY,,1000\n")
    rows, errors = read_transactions("statement.csv", csv_data)
    assert len(rows) == 2 and not errors
    assert rows[0]["direction"] == "DEBIT"
    json_data = json.dumps({"transactions": [
        {"date": "2026-12-16", "description": "ZOMATO",
         "amount": "303.99", "type": "debit"}]}).encode()
    assert len(read_transactions("transactions.json", json_data)[0]) == 1
    txt = b"2026-12-16 | ZOMATO | 303.99 | \n"
    assert len(read_transactions("statement.txt", txt)[0]) == 1
    rows, errors = read_transactions("statement.csv",
        csv_data + b"bad-date,BAD,5,\n")
    assert len(rows) == 2 and errors[0]["row"] == 3


def test_duplicates_stable_and_exact_totals():
    rows, _ = read_transactions("a.csv",
        b"date,description,debit,credit\n"
        b"2026-12-16,Zomato,303.99,\n"
        b"2026-12-15,Salary,,1000\n")
    first = enrich(rows, "PNB")
    second = enrich(rows, "PNB")
    assert [x["fingerprint"] for x in first] == [
        x["fingerprint"] for x in second]
    totals = report(first)
    assert totals["total_debit"] == "303.99"
    assert totals["total_credit"] == "1000.00"
    assert totals["classified_expenses"] == "303.99"


def test_correction_scoped_and_retrieval_only_when_safe(monkeypatch):
    monkeypatch.delenv("AI_CLOUD_ENABLED", raising=False)
    key = "upi aryan"
    category, kind, _, source = smart_classify(
        "UPI/ARYAN", "DEBIT", {key: "Transfer"})
    assert (category, kind, source) == ("Transfer", "transfer", "user_rule")
    assert smart_classify("UPI/UNKNOWN", "DEBIT")[0] == "Unclassified"
    assert retrieve("zomato online order")[0]["category"] == "Food"
    assert "[NUMBER]" in redact("account 1234567890")


def test_reject_amount_only_row_without_type_and_unsupported_extension():
    with pytest.raises(ImportErrorDetail):
        normalize_row({"date": "2026-12-16", "description": "UPI",
                       "amount": "500"})
    with pytest.raises(ImportErrorDetail):
        read_transactions("archive.zip", b"bad")


def test_spreadsheet():
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.append(["Date", "Description", "Debit", "Credit"])
    ws.append(["2026-12-16", "Uber", 25.5, None])
    buf = BytesIO()
    wb.save(buf)
    rows, errors = read_transactions("bank.xlsx", buf.getvalue())
    assert rows[0]["amount"] == "25.50"
    assert not errors
