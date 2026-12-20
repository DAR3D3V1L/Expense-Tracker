# Expense Tracker

A personal expense tracker built with Flask and SQLite. Record purchases in Indian rupees, see how spending changes throughout the month, and find past expenses by name, category, or date.

[Quick start](#quick-start) · [Screenshots](#screenshots) · [Data and privacy](#data-and-privacy) · [Tests](#tests)

![November overview showing weekly spending, category totals and recent expenses](docs/screenshots/dashboard.png)

## Quick start

Install Python 3.10 or newer and Git. In WSL, Linux, or macOS, run the following commands.

```bash
git clone --branch feature/simple-flask-ui https://github.com/DAR3D3V1L/Expense-Tracker.git
cd Expense-Tracker
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py
```

On Windows PowerShell, use `py -m venv .venv` and `.\.venv\Scripts\Activate.ps1` for the virtual environment steps.

Open [localhost on port 8000](http://127.0.0.1:8000), select **Create an account**, and sign in. The app creates its database on first launch. A new account starts empty.

## Screenshots

These screenshots show fictional expenses. Click any image to view it at full size.

### Record a purchase

Enter a description and amount, choose one of 12 categories, then set the purchase date. Select **Save expense** to see the updated month. The same icons appear in the form, dashboard, and expense history.

<table>
<tr><th>Desktop</th><th>Mobile</th></tr>
<tr>
<td width="73%"><img src="docs/screenshots/add-expense.png" alt="Desktop expense form with Food selected among twelve illustrated categories"></td>
<td width="27%"><img src="docs/screenshots/mobile.png" alt="Mobile expense form with a two-column category picker"></td>
</tr>
</table>

### Sign in

<img src="docs/screenshots/login.png" alt="Sign-in form" width="720">

### Review spending

In **All expenses**, combine a search term with a category or month to see the total across all matching pages. Use **Edit** to correct an entry or **Delete** to remove it.

![Expense history with search, category and month filters, filtered total and row actions](docs/screenshots/history.png)

## Data and privacy

- Each account has its own expense history. Amounts are stored as integer paise.
- Back up `instance/tracker.db` and keep `instance/secret.key` private. Both are generated locally and ignored by Git.
- The original repository tracks a separate `instance/expenses.db`. Its older entries have no account owner, so this version leaves them untouched. Create a new account when upgrading.
- For a custom setup, set `TRACKER_DATABASE_URI` to a SQLAlchemy database URI and `SECRET_KEY` to a private, stable value. The included development server is intended for local use.

## Development

Flask serves Jinja templates and local CSS and JavaScript. Flask-SQLAlchemy handles storage, Flask-Login manages sessions, and Flask-WTF protects forms against CSRF. No frontend build step is required.

Category names, colors, and icon IDs live in `CATEGORIES` in [app.py](app.py). The icon artwork is bundled in [categories.svg](static/categories.svg) from [Lucide](https://lucide.dev/) under the [included license](static/LUCIDE-LICENSE.txt).

### Tests

With the virtual environment active, run the test suite against an in-memory database.

```bash
python -m pip install pytest
python -m pytest -q
```
