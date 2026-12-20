# Expense Tracker

A lightweight, responsive personal expense tracker built with Flask, SQLite,
SQLAlchemy, Flask-Login and plain HTML/CSS/JavaScript. No AI services, API keys,
frontend build tools, or external chart libraries are required.

## Features

- Register and sign in; each account sees only its own expenses.
- Add, edit, and delete expenses with a date, INR amount, and category.
- Dashboard with monthly totals, transaction count, average expense,
  weekly spending bars, and a category breakdown.
- Search, filter, and paginate expense history.
- Responsive layouts for desktop and mobile. Amounts are stored in integer paise.
- CSRF protection and hashed passwords.

## Run locally (WSL/Linux/macOS)

Requires Python 3.10+.

```bash
git clone https://github.com/DAR3D3V1L/Expense-Tracker.git
cd Expense-Tracker
git switch feature/simple-flask-ui
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Open http://127.0.0.1:8000 and create an account.

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1`.
Alternatively use `flask --app app run --port 8000`.

## Data and configuration

The application automatically creates `instance/tracker.db` and a local
`instance/secret.key` on first run. Back up both files and do not commit them.
This intentionally uses a new database rather than the original
`instance/expenses.db`: old expense rows had no owner and cannot safely be
assigned to an account automatically. Existing database files are left
untouched; register again to use the new tracker. No old records are imported.
The legacy database is already tracked in the original repository and is left
unchanged. Never use that tracked file for real financial data; if it contains
private data, review the repository history separately.

For local use, the app binds to 127.0.0.1. To deploy publicly, configure a
persistent `SECRET_KEY`, HTTPS, secure cookies, and a production WSGI server.
An alternate SQLite database URI can be supplied via `TRACKER_DATABASE_URI`.

## Tests

```bash
pip install pytest
python -m pytest -q
```
