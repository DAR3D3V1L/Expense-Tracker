# Expense Tracker AI — Financial Intelligence MVP

Existing Flask + SQLite Expense Tracker with an added **review-first financial statement import pipeline**, local transaction categorization, a retrieval-assisted classifier, per-user merchant feedback, and a financial dashboard.

## Current implementation

- Existing registration, login, manual expense CRUD (now with per-user access controls and CSRF-protected mutating forms).
- CSV, JSON, TXT, XLSX and **limited text-based PDF** imports. Protected PDF can be unlocked in memory. Uploaded bytes and passwords are **not** written to the database.
- Strict normalization of date, debit/credit, amount, narration, balance and reference. Decimal arithmetic for financial totals.
- Staged review: users must confirm each import before it contributes to the dashboard. Invalid rows are reported as counts and skipped; review your statements carefully.
- Stable per-account fingerprinting to identify repeated imports. The account label is a user-chosen alias, not your bank account number.
- Optional adjacent running-balance consistency warnings.
- Merchant/category rules, user-scoped corrections, similarity retrieval from labelled examples, and optional cloud LLM classification (off by default). An uncertain classification remains **Unclassified**.
- Bank debits, credits and *known expenses* shown separately. Refunds, loan principal, transfers and investments are not counted as expenses.
- Monthly budgets, simple monthly spending pace, possible recurring merchants, outlier heuristic and a grounded question interface.
- Test suite and GitHub Actions CI definition.

### Honest limitations

This is a **first integration phase**, not a full production financial system. Local retrieval uses token/description similarity, not vector embeddings or an indexed production RAG service. Cloud LLM classification is opt-in and may cost money. The question interface answers a small, deterministic set of financial queries, rather than being a general conversational LLM. The recurring and anomaly features use simple heuristics; forecasting is a 30-day spending pace approximation.

**PDF:** Bank PDF layouts are not standardized. This version only accepts selectable text PDFs where transaction rows appear in the format `YYYY-MM-DD | description | debit | credit | optional balance`. It does not include OCR or a PNB/SBI/HDFC-specific parser. Convert other bank statements to CSV first. Never infer debits or credits from arbitrary extracted text.

**Pending development:** bank-specific PDF extractors and OCR with reconciliation, real vector RAG with user-scoped pgvector, receipt matching, richer conversational queries, loan ledgers and principal/interest breakdown, transaction-aware cross-account transfer matching, forecast evaluation, full audit logs, multi-account identity management, advanced analytics and production migrations.

## Quick start (Python 3.10+)

```bash
git clone https://github.com/DAR3D3V1L/Expense-Tracker.git
cd Expense-Tracker
git checkout feature/ai-finance-import-rag
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Set a unique SECRET_KEY in the environment (do not commit it).
export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
python app.py
```

Open `http://127.0.0.1:8000`, register and log in, then choose **Import statements**. Files are staged for review. Use **Financial dashboard** after confirming.

The app uses a local SQLite database at `instance/expenses.db` unless `DATABASE_URL` is set. It auto-adds the nullable `expense.user_id` column to an old database; existing expenses with no owner are **not assigned to any account** and are therefore hidden to prevent accidental cross-user disclosure. Back up an existing database before upgrading. A proper Alembic migration is recommended before production.

### Supported CSV sample

```csv
Date,Narration,Debit,Credit,Balance,Reference
2026-12-16,ZOMATO,303.99,,1917.19,UPI-001
2026-12-15,SALARY,,1000.00,2221.18,NEFT-002
```

A JSON file can be an array of transactions or `{"transactions": [...]}`. For amount-only input, the `type` or `direction` field must specify debit or credit. TXT uses a CSV-like header or pipe rows, with columns `date | description | debit | credit | balance`.

### Optional AI classifier

By default, the classifier runs **entirely locally**, with deterministic merchant rules and similarity retrieval. To enable an OpenAI model explicitly, set these process environment variables:

```bash
export AI_CLOUD_ENABLED=1
export OPENAI_API_KEY='your-api-key'
export OPENAI_MODEL=gpt-4o-mini
```

Only limited redacted narration, direction and retrieved examples are submitted; the raw document, transaction amounts and PDF password are not. Redaction is heuristic: **do not enable cloud mode for confidential financial data without reviewing the privacy implications and adding stronger PII scrubbing**. Unknown person-to-person payments must be reviewed rather than assumed to be expenses.

### Security notes

The source repository's `main` branch already tracks `instance/expenses.db`. Adding a .gitignore prevents *new* untracked databases from being staged but **does not untrack or erase files already in Git history**. Audit that file for sensitive financial or account information and consider removing it from Git history after making an encrypted backup. No live bank statement should be checked into the repository.

The app is a prototype, not a regulated banking integration. Do not expose the Flask development server to the internet. Configure HTTPS, secure cookies, database backups, migration tooling and stronger monitoring for production.

## Development / tests

```bash
pip install -r requirements.txt pytest
pytest -q
```

GitHub Actions runs the suite on pushes to this feature branch and PRs. Imported data is always user-scoped. Manual expenses are intentionally kept separate from bank transactions to avoid accidental double counting.

## Architecture

- `finance_core.py` — parsers, normalization, categories, fingerprints, arithmetic, reconciliation.
- `finance_rag.py` — local retrieval and optionally redacted LLM categorization.
- `app.py` — Flask models, import review/confirmation, safe CRUD, analytics, assistant routes.
- `templates/` — manual expense, imports, review, dashboard, assistant.
- `tests/` — parsing/accounting and security regression tests.
