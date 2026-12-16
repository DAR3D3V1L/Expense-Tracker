import os
import pytest


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    # These environment variables must be set before importing app.
    os.environ["DATABASE_URL"] = "sqlite:///" + str(tmp_path_factory.mktemp("db") / "test.db")
    os.environ["SECRET_KEY"] = "only-for-testing"
    from app import app, db
    app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    with app.app_context():
        db.create_all()
    return app.test_client()


def register(client, username):
    return client.post("/register", data={
        "username": username, "password": "password123",
        "confirm_password": "password123"}, follow_redirects=True)


def login(client, username):
    return client.post("/login", data={
        "username": username, "password": "password123"},
        follow_redirects=True)


def test_expense_isolation_and_post_delete(client):
    register(client, "alice")
    login(client, "alice")
    client.post("/expense", data={"description": "Coffee", "amount": "100",
                                   "category": "Food"})
    assert b"Coffee" in client.get("/").data
    client.post("/logout")
    register(client, "bobuser")
    login(client, "bobuser")
    assert b"Coffee" not in client.get("/").data
    assert client.get("/update/1").status_code == 404
    assert client.get("/delete/1").status_code == 405
    assert client.post("/delete/1").status_code == 404


def test_import_review_confirm_and_duplicate(client):
    register(client, "testuser")
    login(client, "testuser")
    data = b"Date,Narration,Debit,Credit\n2026-12-16,Zomato,100.00,\n"
    def upload():
        return client.post("/imports", data={
            "account_label": "Savings",
            "file": ( __import__("io").BytesIO(data), "test.csv") },
            content_type="multipart/form-data", follow_redirects=True)
    assert b"Review" in upload().data
    assert b"100.00" in client.get("/imports/1").data
    client.post("/imports/1/confirm")
    assert b"100.00" in client.get("/dashboard").data
    assert b"duplicates" in upload().data
