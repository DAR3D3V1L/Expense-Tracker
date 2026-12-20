from datetime import date
import re

import pytest

from app import Expense, create_app, db, money


@pytest.fixture
def app():
    return create_app({
        "TESTING": True,
        "SECRET_KEY": "testing-only",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
    })


def submit(client, path, data, source=None):
    page = client.get(source or path)
    token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()
    return client.post(path, data={**data, "csrf_token": token})


def register(client, name):
    return submit(client, "/register", {
        "username": name, "password": "test-password", "confirm_password": "test-password",
    })


def login(client, name):
    register(client, name)
    return submit(client, "/login", {"username": name, "password": "test-password"})


def entry(client, **overrides):
    return submit(client, "/expense", {
        "description": "Morning coffee", "amount": "125.35", "category": "Food",
        "spent_on": date.today().isoformat(), **overrides,
    })


def test_auth_empty_dashboard_and_create(app):
    client = app.test_client()
    assert client.get("/").status_code == 302
    assert login(client, "alice").status_code == 302
    assert b"No expenses found" in client.get("/").data
    assert entry(client).status_code == 302
    response = client.get("/")
    assert response.status_code == 200
    assert b"Morning coffee" in response.data
    assert "₹125.35" in response.text
    assert b"Spending activity" in response.data
    assert b"Food" in response.data


def test_edit_delete(app):
    client = app.test_client()
    login(client, "alice")
    entry(client)
    assert client.get("/update/1").status_code == 200
    assert submit(client, "/update/1", {
        "description": "Bus fare", "amount": "42.50", "category": "Transport",
        "spent_on": date.today().isoformat(),
    }).status_code == 302
    assert b"Bus fare" in client.get("/expenses").data
    assert client.get("/delete/1").status_code == 405
    assert submit(client, "/delete/1", {}, source="/expenses").status_code == 302
    assert b"No expenses found" in client.get("/expenses").data


def test_privacy(app):
    first, second = app.test_client(), app.test_client()
    login(first, "alice")
    entry(first)
    login(second, "bobby")
    assert b"Morning coffee" not in second.get("/").data
    assert b"Morning coffee" not in second.get("/expenses").data
    assert second.get("/update/1").status_code == 404
    assert submit(second, "/delete/1", {}, source="/expenses").status_code == 404
    with app.app_context():
        assert Expense.query.count() == 1


@pytest.mark.parametrize("amount", ["NaN", "-1", "0", "1.001", "Infinity", "10000001"])
def test_invalid_amount(app, amount):
    client = app.test_client()
    login(client, "alice")
    assert entry(client, amount=amount).status_code == 400
    with app.app_context():
        assert Expense.query.count() == 0


def test_csrf_and_duplicate_registration(app):
    client = app.test_client()
    assert register(client, "alice").status_code == 302
    assert b"already taken" in register(client, "alice").data
    submit(client, "/login", {"username": "alice", "password": "test-password"})
    assert client.post("/expense", data={"description": "No token"}).status_code == 400
    assert client.get("/logout").status_code == 405
    assert submit(client, "/logout", {}, source="/").status_code == 302


def test_filters_and_exact_money(app):
    client = app.test_client()
    login(client, "alice")
    entry(client, amount="0.10")
    entry(client, description="Bus", category="Transport", amount="0.20")
    assert "₹0.30" in client.get("/").text
    response = client.get("/expenses?q=Bus&category=Transport")
    assert b"Bus" in response.data and b"Morning coffee" not in response.data
    assert "₹0.20" in response.text
    assert client.get("/?month=bad").status_code == 400
    assert money(123456789) == "₹12,34,567.89"


def test_category_icons_and_edit_selection(app):
    from xml.etree import ElementTree
    from app import CATEGORIES

    client = app.test_client()
    login(client, "alice")
    sprite = ElementTree.fromstring(client.get("/static/categories.svg").data)
    symbols = {node.attrib["id"] for node in sprite}
    assert len(symbols) == len(CATEGORIES)
    form = client.get("/expense").text
    for category, (_, icon) in CATEGORIES.items():
        assert icon in symbols
        assert f'categories.svg#{icon}"' in form
        assert f'name="category" value="{category}"' in form
    entry(client, category="Transport")
    assert 'value="Transport" required checked' in client.get("/update/1").text
    assert "categories.svg#bus" in client.get("/expenses").text
    assert "categories.svg#bus" in client.get("/").text
