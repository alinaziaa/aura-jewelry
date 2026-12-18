import json
import sqlite3
from datetime import datetime, timezone

import app as store


def setup_store(monkeypatch, tmp_path):
    database_path = str(tmp_path / "test-store.sqlite3")
    monkeypatch.setitem(store.app.config, "DATABASE_PATH", database_path)
    store.initialize_database(database_path)
    product = {
        "id": "a" * 32,
        "name": "Pearl Ring",
        "category": "rings",
        "price": 2500,
        "image": "collection/ring1.jpg",
        "description": "A delicate pearl ring.",
    }
    with store.database_connection(database_path) as connection:
        connection.execute(
            """
            INSERT INTO products (id, name, category, price, image, description)
            VALUES (:id, :name, :category, :price, :image, :description)
            """,
            product,
        )
    return database_path, product, store.app.test_client()


def sign_in(client, database_path):
    user = {
        "id": "b" * 32,
        "name": "AURA Customer",
        "email": "customer@example.com",
        "password_hash": store.generate_password_hash("correct-horse-battery"),
    }
    with store.database_connection(database_path) as connection:
        connection.execute(
            """
            INSERT INTO users (id, name, email, password_hash, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                user["id"],
                user["name"],
                user["email"],
                user["password_hash"],
                datetime.now(timezone.utc).isoformat(),
            ),
        )
    with client.session_transaction() as session:
        session["user_id"] = user["id"]
        session["csrf_token"] = "test-csrf-token"
    return user


def test_product_api_lists_catalog_and_rejects_unknown_category(monkeypatch, tmp_path):
    _, product, client = setup_store(monkeypatch, tmp_path)

    response = client.get("/api/products/rings")

    assert response.status_code == 200
    assert response.json[0]["id"] == product["id"]
    assert client.get("/api/products/not-a-category").status_code == 404


def test_storefront_shows_landing_page_before_authentication(monkeypatch, tmp_path):
    _, _, client = setup_store(monkeypatch, tmp_path)

    page = client.get("/")
    login_page = client.get("/login")
    register_page = client.get("/register")
    stylesheet = client.get("/static/CSS/style.css")

    assert page.status_code == 200
    assert b"Welcome to AURA" in page.data
    assert b'href="/login"' in page.data
    assert b'href="/register"' in page.data
    assert login_page.status_code == 200
    assert register_page.status_code == 200
    assert b"Create your account" in register_page.data
    assert stylesheet.status_code == 200


def test_signed_in_customer_root_redirects_to_store_home(monkeypatch, tmp_path):
    database_path, _, client = setup_store(monkeypatch, tmp_path)
    sign_in(client, database_path)

    response = client.get("/")

    assert response.status_code == 302
    assert response.location.endswith("/home")


def test_redirect_target_rejects_external_urls():
    with store.app.test_request_context():
        assert store.safe_next_url("https://example.com") == "/shop"
        assert store.safe_next_url("//example.com") == "/shop"
        assert store.safe_next_url("/\\example.com") == "/shop"
        assert store.safe_next_url("/orders") == "/orders"


def test_registration_hashes_password_and_login_starts_session(monkeypatch, tmp_path):
    database_path, _, client = setup_store(monkeypatch, tmp_path)
    register_page = client.get("/register")
    with client.session_transaction() as session:
        token = session["csrf_token"]

    created = client.post(
        "/register",
        data={
            "csrf_token": token,
            "name": "New Customer",
            "email": "new@example.com",
            "password": "safe-password-123",
        },
    )
    with store.database_connection(database_path) as connection:
        user = connection.execute(
            "SELECT * FROM users WHERE email = ?", ("new@example.com",)
        ).fetchone()

    assert created.status_code == 302
    assert created.location.endswith("/shop")
    assert user["password_hash"] != "safe-password-123"
    assert store.check_password_hash(user["password_hash"], "safe-password-123")

    with client.session_transaction() as session:
        logout_token = session["csrf_token"]
    client.post("/logout", data={"csrf_token": logout_token})
    login_page = client.get("/login")
    with client.session_transaction() as session:
        login_token = session["csrf_token"]
    signed_in = client.post(
        "/login",
        data={
            "csrf_token": login_token,
            "email": "new@example.com",
            "password": "safe-password-123",
        },
    )

    assert register_page.status_code == 200
    assert login_page.status_code == 200
    assert signed_in.status_code == 302
    assert signed_in.location.endswith("/shop")


def test_registration_rejects_bad_password_and_duplicate_email(monkeypatch, tmp_path):
    _, _, client = setup_store(monkeypatch, tmp_path)
    client.get("/register")
    with client.session_transaction() as session:
        token = session["csrf_token"]
    form = {
        "csrf_token": token,
        "name": "New Customer",
        "email": "new@example.com",
        "password": "safe-password-123",
    }

    weak_password = client.post("/register", data={**form, "password": "short"})
    created = client.post("/register", data=form)
    with client.session_transaction() as session:
        new_token = session["csrf_token"]
    duplicate = client.post("/register", data={**form, "csrf_token": new_token})

    assert weak_password.status_code == 400
    assert created.status_code == 302
    assert duplicate.status_code == 409


def test_mood_page_recommends_catalog_items_for_selected_feeling(monkeypatch, tmp_path):
    database_path, _, client = setup_store(monkeypatch, tmp_path)
    sign_in(client, database_path)

    response = client.get("/mood?mood=romantic&max_price=3000")

    assert response.status_code == 200
    assert b"Your Romantic Edit" in response.data
    assert b"Pearl Ring" in response.data
    with store.database_connection(database_path) as connection:
        user = connection.execute("SELECT preferred_mood FROM users").fetchone()
    assert user["preferred_mood"] == "romantic"


def test_signed_in_customer_pages_render_separately(monkeypatch, tmp_path):
    database_path, product, client = setup_store(monkeypatch, tmp_path)
    sign_in(client, database_path)
    routes = [
        "/home",
        "/shop",
        f"/product/{product['id']}",
        "/mood",
        "/wishlist",
        "/cart",
        "/checkout",
        "/orders",
        "/account",
        "/about",
        "/contact",
    ]

    responses = [client.get(path) for path in routes]

    assert all(response.status_code == 200 for response in responses)
    assert b"Your mood edit" in responses[8].data


def test_wishlist_changes_are_saved_to_signed_in_account(monkeypatch, tmp_path):
    database_path, product, client = setup_store(monkeypatch, tmp_path)
    user = sign_in(client, database_path)
    headers = {"X-CSRF-Token": "test-csrf-token"}

    saved = client.post(
        "/api/wishlist",
        json={"product_id": product["id"], "action": "add"},
        headers=headers,
    )
    with store.database_connection(database_path) as connection:
        wishlist = json.loads(
            connection.execute(
                "SELECT wishlist_json FROM users WHERE id = ?", (user["id"],)
            ).fetchone()["wishlist_json"]
        )
    removed = client.post(
        "/api/wishlist",
        json={"product_id": product["id"], "action": "remove"},
        headers=headers,
    )

    assert saved.status_code == 200
    assert wishlist == [product["id"]]
    assert removed.status_code == 200


def test_order_uses_catalog_price_not_submitted_price(monkeypatch, tmp_path):
    database_path, product, client = setup_store(monkeypatch, tmp_path)
    user = sign_in(client, database_path)

    response = client.post(
        "/api/orders",
        json={
            "name": "AURA Customer",
            "phone": "+92 300 1234567",
            "address": "12 Garden Street, Lahore",
            "items": [{"id": product["id"], "quantity": 2, "price": 1}],
        },
        headers={"X-CSRF-Token": "test-csrf-token"},
    )
    with store.database_connection(database_path) as connection:
        order = connection.execute("SELECT * FROM orders").fetchone()

    assert response.status_code == 201
    assert response.json["total"] == 5000
    assert order["user_id"] == user["id"]
    assert json.loads(order["items_json"])[0]["unit_price"] == 2500
    assert order["payment_method"] == "cash_on_delivery"
    order_history = client.get(f"/orders?placed={response.json['order_id']}")
    assert order_history.status_code == 200
    assert b"Pearl Ring" in order_history.data


def test_order_rejects_invalid_id_and_missing_catalog_product(monkeypatch, tmp_path):
    database_path, _, client = setup_store(monkeypatch, tmp_path)
    sign_in(client, database_path)
    customer = {
        "name": "AURA Customer",
        "phone": "03001234567",
        "address": "12 Garden Street, Lahore",
    }
    headers = {"X-CSRF-Token": "test-csrf-token"}

    invalid_id = client.post(
        "/api/orders", json={**customer, "items": [{"id": "bad-id"}]}, headers=headers
    )
    missing_product = client.post(
        "/api/orders",
        json={**customer, "items": [{"id": "c" * 32, "quantity": 1}]},
        headers=headers,
    )

    assert invalid_id.status_code == 400
    assert missing_product.status_code == 409


def test_local_stylist_recommends_catalog_items_without_api_key(monkeypatch, tmp_path):
    _, product, client = setup_store(monkeypatch, tmp_path)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    response = client.post(
        "/api/assistant",
        json={"messages": [{"role": "user", "content": "romantic ring under 3000"}]},
    )

    assert response.status_code == 200
    assert "romantic" in response.json["reply"]
    assert response.json["products"][0]["name"] == product["name"]
    assert response.json["products"][0]["price"] == product["price"]
    assert response.json["products"][0]["url"].endswith(f"/product/{product['id']}")


def test_local_stylist_handles_budget_with_no_matching_products(monkeypatch, tmp_path):
    _, _, client = setup_store(monkeypatch, tmp_path)

    response = client.post(
        "/api/assistant",
        json={"messages": [{"role": "user", "content": "ring under 100"}]},
    )

    assert response.status_code == 200
    assert response.json["products"] == []
    assert "under PKR 100" in response.json["reply"]


def test_admin_routes_require_login_and_csrf(monkeypatch, tmp_path):
    database_path, _, client = setup_store(monkeypatch, tmp_path)
    monkeypatch.setenv("ADMIN_PASSWORD", "a-strong-test-password")
    client.get("/admin")
    with client.session_transaction() as session:
        initial_token = session["csrf_token"]
    login = client.post(
        "/admin/login",
        json={"password": "a-strong-test-password"},
        headers={"X-CSRF-Token": initial_token},
    )
    assert login.status_code == 200
    token = login.json["csrf_token"]

    missing_token = client.post(
        "/api/admin/products",
        json={
            "name": "New Product",
            "category": "rings",
            "price": 500,
            "image": "collection/ring1.jpg",
        },
    )
    invalid_product = client.post(
        "/api/admin/products",
        json={
            "name": "Unsafe Product",
            "category": "rings",
            "price": 500,
            "image": "../secret.jpg",
        },
        headers={"X-CSRF-Token": token},
    )
    assert missing_token.status_code == 403
    assert invalid_product.status_code == 400
    assert client.get("/api/admin/products").status_code == 200

    with store.database_connection(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 1


def test_sqlite_is_available_and_health_check_succeeds(monkeypatch, tmp_path):
    _, _, client = setup_store(monkeypatch, tmp_path)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json == {"status": "ok", "database": "connected"}
