import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import uuid
from datetime import datetime, timezone
from functools import wraps
from urllib.parse import urlsplit

from dotenv import load_dotenv
from flask import Flask, abort, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from storage import DEFAULT_DATABASE_PATH, database_connection, initialize_database


load_dotenv()
app = Flask(__name__)
app.config.update(
    SECRET_KEY=os.environ.get("SESSION_SECRET") or secrets.token_hex(32),
    DATABASE_PATH=os.environ.get("DATABASE_PATH", DEFAULT_DATABASE_PATH),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "").lower()
    in {"1", "true", "yes"},
    MAX_CONTENT_LENGTH=64 * 1024,
)
initialize_database(app.config["DATABASE_PATH"])

CATEGORIES = {"pendants", "rings", "bracelets", "earrings"}
ORDER_STATUSES = {"new", "confirmed", "shipped", "delivered", "cancelled"}
PHONE_PATTERN = re.compile(r"^\+?[0-9][0-9\s()-]{6,19}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ID_PATTERN = re.compile(r"^[a-f0-9]{32}$")
MOOD_PROFILES = {
    "romantic": {
        "title": "Romantic",
        "symbol": "♡",
        "short": "Soft, thoughtful details",
        "description": "Soft details, graceful pearls, and pieces made for meaningful moments.",
        "keywords": {"heart": 5, "pearl": 3, "rose": 3, "floral": 3, "love": 4, "drop": 1},
        "categories": {"pendants": 2, "earrings": 1},
    },
    "confident": {
        "title": "Confident",
        "symbol": "✦",
        "short": "Bold pieces that stand out",
        "description": "Make an entrance with bold silhouettes and statement sparkle.",
        "keywords": {"statement": 4, "royal": 3, "crown": 3, "sunburst": 2, "chandelier": 3, "bold": 3},
        "categories": {"earrings": 2, "rings": 1},
    },
    "calm": {
        "title": "Calm",
        "symbol": "◌",
        "short": "Quiet, minimal designs",
        "description": "Quiet, minimal designs for a relaxed and polished everyday look.",
        "keywords": {"minimal": 4, "delicate": 3, "silver": 2, "simple": 3, "daily": 2, "sleek": 3},
        "categories": {"bracelets": 1, "rings": 1},
    },
    "joyful": {
        "title": "Joyful",
        "symbol": "✧",
        "short": "Color and a little sparkle",
        "description": "A little color and sparkle to celebrate a bright day.",
        "keywords": {"sapphire": 3, "emerald": 3, "ruby": 3, "sparkling": 2, "crystal": 2, "golden": 2},
        "categories": {"earrings": 1, "pendants": 1},
    },
    "festive": {
        "title": "Festive",
        "symbol": "✺",
        "short": "Ready for the celebration",
        "description": "Eye-catching finishing touches for parties, weddings, and celebrations.",
        "keywords": {"royal": 3, "party": 4, "festive": 4, "wedding": 4, "luxury": 2, "chandelier": 3},
        "categories": {"earrings": 2, "pendants": 1},
    },
    "everyday": {
        "title": "Everyday",
        "symbol": "○",
        "short": "Easy favorites for daily wear",
        "description": "Comfortable, easy-to-style favorites for wherever the day takes you.",
        "keywords": {"daily": 4, "minimal": 3, "delicate": 2, "classic": 2, "sleek": 2, "comfortable": 3},
        "categories": {"bracelets": 1, "rings": 1},
    },
}


def new_id():
    return uuid.uuid4().hex


def valid_id(value):
    return isinstance(value, str) and bool(ID_PATTERN.fullmatch(value))


def csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def valid_form_csrf():
    token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    saved_token = session.get("csrf_token", "")
    return bool(saved_token and hmac.compare_digest(token, saved_token))


def current_user():
    user_id = session.get("user_id")
    if not valid_id(user_id):
        return None
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            row = connection.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
    except sqlite3.Error:
        app.logger.exception("Could not load signed-in account")
        return None
    if not row:
        return None
    user = dict(row)
    user["wishlist"] = json.loads(user.pop("wishlist_json") or "[]")
    return user


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not current_user():
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)

    return wrapped


def safe_next_url(target):
    if not target:
        return url_for("shop")
    parsed = urlsplit(target)
    if (
        parsed.scheme
        or parsed.netloc
        or not parsed.path.startswith("/")
        or parsed.path.startswith("//")
        or "\\" in target
    ):
        return url_for("shop")
    return target


def serialize_product(product):
    return {
        "id": product["id"],
        "name": product["name"],
        "category": product["category"],
        "price": product["price"],
        "image": product["image"],
        "description": product.get("description", ""),
    }


def get_product(product_id):
    with database_connection(app.config["DATABASE_PATH"]) as connection:
        row = connection.execute(
            "SELECT * FROM products WHERE id = ?", (product_id,)
        ).fetchone()
    return dict(row) if row else None


def get_products(category=None, max_price=None, search=None, exclude_id=None, limit=None):
    conditions = []
    values = []
    if category:
        conditions.append("category = ?")
        values.append(category)
    if max_price:
        conditions.append("price <= ?")
        values.append(max_price)
    if search:
        escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        conditions.append("(name LIKE ? ESCAPE '\\' OR description LIKE ? ESCAPE '\\')")
        values.extend((f"%{escaped}%", f"%{escaped}%"))
    if exclude_id:
        conditions.append("id != ?")
        values.append(exclude_id)
    sql = "SELECT * FROM products"
    if conditions:
        sql += " WHERE " + " AND ".join(conditions)
    sql += " ORDER BY name COLLATE NOCASE"
    if limit:
        sql += " LIMIT ?"
        values.append(limit)
    with database_connection(app.config["DATABASE_PATH"]) as connection:
        rows = connection.execute(sql, values).fetchall()
    return [dict(row) for row in rows]


def valid_product_data(payload):
    if not isinstance(payload, dict):
        return None
    name = payload.get("name")
    category = payload.get("category")
    price = payload.get("price")
    image = payload.get("image")
    description = payload.get("description", "")
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 120:
        return None
    if not isinstance(category, str) or category not in CATEGORIES:
        return None
    if isinstance(price, bool) or not isinstance(price, (int, float)):
        return None
    if not math.isfinite(price) or price <= 0 or price > 10000000 or int(price) != price:
        return None
    if not isinstance(image, str) or not re.fullmatch(
        r"collection/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)", image
    ):
        return None
    image_path = os.path.join(app.static_folder, "images", *image.split("/"))
    if not os.path.isfile(image_path):
        return None
    if not isinstance(description, str) or len(description) > 1000:
        return None
    return {
        "name": name.strip(),
        "category": category,
        "price": int(price),
        "image": image,
        "description": description.strip(),
    }


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("is_admin"):
            return jsonify({"error": "Admin login required"}), 401
        return view(*args, **kwargs)

    return wrapped


def csrf_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        token = request.headers.get("X-CSRF-Token", "")
        saved_token = session.get("csrf_token", "")
        if not saved_token or not hmac.compare_digest(token, saved_token):
            return jsonify({"error": "Invalid or missing CSRF token"}), 403
        return view(*args, **kwargs)

    return wrapped


@app.context_processor
def shared_template_context():
    return {
        "signed_in_user": current_user(),
        "csrf_token": csrf_token(),
        "store_email": os.environ.get("STORE_EMAIL", "support@example.com"),
        "store_phone": os.environ.get("STORE_PHONE", "+92 3XX XXXXXXX"),
        "store_address": os.environ.get(
            "STORE_ADDRESS", "Add your business address before launch"
        ),
        "moods": MOOD_PROFILES,
        "category_images": {
            "pendants": "images/collection/pendant2.jpg",
            "rings": "images/collection/ring2.jpg",
            "bracelets": "images/collection/bracelet4.jpg",
            "earrings": "images/collection/earing2.jpg",
        },
    }


@app.get("/")
def home():
    if current_user():
        return redirect(url_for("home_page"))
    return render_template("landing.html")


@app.get("/home")
@login_required
def home_page():
    return render_template(
        "index.html",
        moods=MOOD_PROFILES,
        categories=sorted(CATEGORIES),
    )


@app.get("/login")
def login():
    if current_user():
        return redirect(url_for("shop"))
    return render_template(
        "auth.html",
        mode="login",
        next_url=safe_next_url(request.args.get("next")),
    )


@app.post("/login")
def login_submit():
    if not valid_form_csrf():
        return render_template(
            "auth.html",
            mode="login",
            next_url=safe_next_url(request.form.get("next")),
            error="Session expired. Refresh the page and try again.",
        ), 400
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    next_url = safe_next_url(request.form.get("next"))
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            user = connection.execute(
                "SELECT * FROM users WHERE email = ? COLLATE NOCASE", (email,)
            ).fetchone()
    except sqlite3.Error:
        app.logger.exception("Could not sign in")
        return render_template(
            "auth.html",
            mode="login",
            next_url=next_url,
            error="Account service is unavailable. Please try again.",
        ), 503
    if not user or not check_password_hash(user["password_hash"], password):
        return render_template(
            "auth.html",
            mode="login",
            next_url=next_url,
            error="Email or password is incorrect.",
        ), 401
    session.clear()
    session["user_id"] = user["id"]
    csrf_token()
    return redirect(next_url)


@app.get("/register")
def register():
    if current_user():
        return redirect(url_for("shop"))
    return render_template("auth.html", mode="register", next_url=url_for("shop"))


@app.post("/register")
def register_submit():
    if not valid_form_csrf():
        return render_template(
            "auth.html",
            mode="register",
            next_url=url_for("shop"),
            error="Session expired. Refresh the page and try again.",
        ), 400
    name = request.form.get("name", "").strip()
    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    if not 2 <= len(name) <= 100:
        error = "Enter your name (2 to 100 characters)."
    elif len(email) > 254 or not EMAIL_PATTERN.fullmatch(email):
        error = "Enter a valid email address."
    elif len(password) < 8 or len(password) > 128:
        error = "Password must be between 8 and 128 characters."
    else:
        error = None
    if error:
        return render_template(
            "auth.html", mode="register", next_url=url_for("shop"), error=error
        ), 400
    user_id = new_id()
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            connection.execute(
                """
                INSERT INTO users (id, name, email, password_hash, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    name,
                    email,
                    generate_password_hash(password),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
    except sqlite3.IntegrityError:
        return render_template(
            "auth.html",
            mode="register",
            next_url=url_for("shop"),
            error="An account with that email already exists. Please sign in.",
        ), 409
    except sqlite3.Error:
        app.logger.exception("Could not create customer account")
        return render_template(
            "auth.html",
            mode="register",
            next_url=url_for("shop"),
            error="Account service is unavailable. Please try again.",
        ), 503
    session.clear()
    session["user_id"] = user_id
    csrf_token()
    return redirect(url_for("shop"))


@app.post("/logout")
@login_required
def logout():
    if not valid_form_csrf():
        return jsonify({"error": "Invalid or missing CSRF token"}), 403
    session.clear()
    return redirect(url_for("login"))


@app.get("/shop")
@login_required
def shop():
    category = request.args.get("category", "all").lower()
    if category != "all" and category not in CATEGORIES:
        abort(404)
    search = request.args.get("q", "").strip()[:100]
    try:
        products = [
            serialize_product(product)
            for product in get_products(
                category=None if category == "all" else category,
                search=search,
            )
        ]
    except sqlite3.Error:
        app.logger.exception("Could not load storefront products")
        abort(503, description="Product catalog is temporarily unavailable.")
    return render_template(
        "shop.html",
        products=products,
        categories=sorted(CATEGORIES),
        selected_category=category,
        search=search,
    )


@app.get("/product/<product_id>")
@login_required
def product_detail(product_id):
    if not valid_id(product_id):
        abort(404)
    try:
        product = get_product(product_id)
        if not product:
            abort(404)
        product = serialize_product(product)
        related = [
            serialize_product(item)
            for item in get_products(
                category=product["category"], exclude_id=product_id, limit=4
            )
        ]
    except sqlite3.Error:
        app.logger.exception("Could not load product details")
        abort(503, description="Product catalog is temporarily unavailable.")
    return render_template("product.html", product=product, related=related)


@app.get("/mood")
@login_required
def mood_page():
    mood = request.args.get("mood", "").lower()
    if mood and mood not in MOOD_PROFILES:
        abort(404)
    max_price = request.args.get("max_price", type=int)
    if max_price is not None and not 1 <= max_price <= 10000000:
        max_price = None
    products = []
    selected_profile = MOOD_PROFILES.get(mood)
    if selected_profile:
        try:
            catalog = get_products(max_price=max_price)
        except sqlite3.Error:
            app.logger.exception("Could not load mood recommendations")
            abort(503, description="Product catalog is temporarily unavailable.")

        def score(product):
            text = f"{product['name']} {product.get('description', '')}".lower()
            return sum(
                weight
                for keyword, weight in selected_profile["keywords"].items()
                if keyword in text
            ) + selected_profile["categories"].get(product["category"], 0)

        products = [
            serialize_product(item)
            for item in sorted(catalog, key=lambda item: (-score(item), item["price"]))
        ][:12]
        try:
            with database_connection(app.config["DATABASE_PATH"]) as connection:
                connection.execute(
                    "UPDATE users SET preferred_mood = ? WHERE id = ?",
                    (mood, session["user_id"]),
                )
        except sqlite3.Error:
            app.logger.exception("Could not save mood preference")
    return render_template(
        "mood.html",
        moods=MOOD_PROFILES,
        selected_mood=mood,
        selected_profile=selected_profile,
        max_price=max_price,
        products=products,
    )


@app.get("/wishlist")
@login_required
def wishlist_page():
    user = current_user()
    try:
        products = [
            serialize_product(product)
            for product_id in user.get("wishlist", [])
            if (product := get_product(product_id))
        ]
    except sqlite3.Error:
        app.logger.exception("Could not load wishlist")
        abort(503, description="Wishlist is temporarily unavailable.")
    return render_template("wishlist.html", products=products)


@app.get("/cart")
@login_required
def cart_page():
    return render_template("cart.html")


@app.get("/checkout")
@login_required
def checkout_page():
    return render_template("checkout.html", user=current_user())


@app.get("/orders")
@login_required
def order_history():
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            rows = connection.execute(
                """
                SELECT * FROM orders WHERE user_id = ?
                ORDER BY created_at DESC LIMIT 100
                """,
                (session["user_id"],),
            ).fetchall()
        orders = []
        for row in rows:
            order = dict(row)
            order["id"] = order.pop("id")
            order["items"] = json.loads(order.pop("items_json"))
            order["customer"] = {
                "name": order.pop("customer_name"),
                "phone": order.pop("customer_phone"),
                "address": order.pop("customer_address"),
            }
            order["created_at"] = datetime.fromisoformat(order["created_at"])
            orders.append(order)
    except sqlite3.Error:
        app.logger.exception("Could not load customer orders")
        abort(503, description="Order history is temporarily unavailable.")
    return render_template("orders.html", orders=orders)


@app.get("/account")
@login_required
def account_page():
    return render_template("account.html", user=current_user())


@app.get("/about")
@login_required
def about_page():
    return render_template("about.html")


@app.get("/contact")
@login_required
def contact_page():
    return render_template("contact.html")


@app.post("/api/wishlist")
@login_required
def update_wishlist():
    token = request.headers.get("X-CSRF-Token", "")
    saved_token = session.get("csrf_token", "")
    if not saved_token or not hmac.compare_digest(token, saved_token):
        return jsonify({"error": "Invalid or missing CSRF token"}), 403
    payload = request.get_json(silent=True)
    product_id = payload.get("product_id") if isinstance(payload, dict) else None
    action = payload.get("action") if isinstance(payload, dict) else None
    if not valid_id(product_id):
        return jsonify({"error": "Invalid product"}), 400
    if action not in {"add", "remove"}:
        return jsonify({"error": "Invalid wishlist action"}), 400
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            product = connection.execute(
                "SELECT id FROM products WHERE id = ?", (product_id,)
            ).fetchone()
            if not product:
                return jsonify({"error": "Product not found"}), 404
            user = connection.execute(
                "SELECT wishlist_json FROM users WHERE id = ?",
                (session["user_id"],),
            ).fetchone()
            wishlist = json.loads(user["wishlist_json"] or "[]")
            if action == "add" and product_id not in wishlist:
                wishlist.append(product_id)
            if action == "remove":
                wishlist = [item for item in wishlist if item != product_id]
            connection.execute(
                "UPDATE users SET wishlist_json = ? WHERE id = ?",
                (json.dumps(wishlist), session["user_id"]),
            )
        return jsonify({"status": action})
    except sqlite3.Error:
        app.logger.exception("Could not update wishlist")
        return jsonify({"error": "Wishlist could not be updated"}), 503


@app.get("/health")
def health():
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            connection.execute("SELECT 1").fetchone()
    except sqlite3.Error:
        app.logger.exception("SQLite health check failed")
        return jsonify({"status": "degraded", "database": "unavailable"}), 503
    return jsonify({"status": "ok", "database": "connected"})


@app.get("/api/products/<category>")
def get_by_category(category):
    category = category.lower()
    if category != "all" and category not in CATEGORIES:
        return jsonify({"error": "Unknown product category"}), 404
    try:
        products = get_products(category=None if category == "all" else category)
        return jsonify([serialize_product(product) for product in products])
    except sqlite3.Error:
        app.logger.exception("Could not load products")
        return jsonify({"error": "Product catalog is temporarily unavailable"}), 503


@app.post("/api/orders")
@login_required
def create_order():
    if not valid_form_csrf():
        return jsonify({"error": "Session expired. Refresh the page and try again."}), 403
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "A JSON order is required"}), 400
    name = payload.get("name")
    phone = payload.get("phone")
    address = payload.get("address")
    items = payload.get("items")
    if not isinstance(name, str) or not 2 <= len(name.strip()) <= 120:
        return jsonify({"error": "Enter a valid full name"}), 400
    if not isinstance(phone, str) or not PHONE_PATTERN.fullmatch(phone.strip()):
        return jsonify({"error": "Enter a valid phone number"}), 400
    if not isinstance(address, str) or not 8 <= len(address.strip()) <= 500:
        return jsonify({"error": "Enter a complete shipping address"}), 400
    if not isinstance(items, list) or not 1 <= len(items) <= 30:
        return jsonify({"error": "Your bag must contain 1 to 30 products"}), 400
    quantities = {}
    for item in items:
        if not isinstance(item, dict):
            return jsonify({"error": "Invalid product in your bag"}), 400
        product_id = item.get("id")
        quantity = item.get("quantity", 1)
        if (
            not valid_id(product_id)
            or isinstance(quantity, bool)
            or not isinstance(quantity, int)
            or not 1 <= quantity <= 20
        ):
            return jsonify({"error": "Invalid product or quantity"}), 400
        quantities[product_id] = quantities.get(product_id, 0) + quantity
        if quantities[product_id] > 20:
            return jsonify({"error": "A product quantity cannot exceed 20"}), 400

    try:
        placeholders = ",".join("?" for _ in quantities)
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            product_rows = connection.execute(
                f"SELECT * FROM products WHERE id IN ({placeholders})",
                list(quantities),
            ).fetchall()
            if len(product_rows) != len(quantities):
                return jsonify(
                    {"error": "A product is no longer available. Refresh your bag."}
                ), 409
            order_items = []
            total = 0
            for row in product_rows:
                product = dict(row)
                quantity = quantities[product["id"]]
                unit_price = int(product["price"])
                total += unit_price * quantity
                order_items.append(
                    {
                        "product_id": product["id"],
                        "name": product["name"],
                        "quantity": quantity,
                        "unit_price": unit_price,
                    }
                )
            order_id = new_id()
            connection.execute(
                """
                INSERT INTO orders (
                    id, user_id, customer_name, customer_phone, customer_address,
                    items_json, total, currency, payment_method, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PKR', 'cash_on_delivery', 'new', ?)
                """,
                (
                    order_id,
                    session["user_id"],
                    name.strip(),
                    phone.strip(),
                    address.strip(),
                    json.dumps(order_items),
                    total,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        return jsonify({"order_id": order_id, "total": total, "status": "new"}), 201
    except sqlite3.Error:
        app.logger.exception("Could not save order")
        return jsonify({"error": "Order could not be saved. Please try again."}), 503


@app.post("/api/assistant")
def assistant_reply():
    payload = request.get_json(silent=True)
    messages = payload.get("messages") if isinstance(payload, dict) else None
    if not isinstance(messages, list) or not messages:
        return jsonify({"error": "Send a message to the jewelry assistant"}), 400
    if len(messages) > 8:
        return jsonify({"error": "Please start a new chat"}), 400
    conversation = []
    for message in messages:
        if (
            not isinstance(message, dict)
            or message.get("role") not in {"user", "assistant"}
            or not isinstance(message.get("content"), str)
            or not message["content"].strip()
            or len(message["content"]) > 1000
        ):
            return jsonify({"error": "Invalid chat message"}), 400
        conversation.append({"role": message["role"], "content": message["content"]})
    latest_message = next(
        (message["content"].strip().lower() for message in reversed(conversation)
         if message["role"] == "user"),
        "",
    )
    budget = extract_stylist_budget(latest_message)
    category = detect_stylist_category(latest_message)
    mood = detect_stylist_mood(latest_message)
    if not any((budget, category, mood, stylist_search_terms(latest_message))):
        return jsonify(
            {
                "reply": (
                    "Tell me a mood, occasion, jewellery type, or budget. "
                    "For example: romantic earrings under 5000."
                ),
                "products": [],
            }
        )
    try:
        catalog = get_products(max_price=budget, limit=80)
        if category:
            catalog = [product for product in catalog if product["category"] == category]
    except sqlite3.Error:
        app.logger.exception("Could not load catalog for assistant")
        return jsonify({"error": "The product catalog is temporarily unavailable"}), 503

    profile = MOOD_PROFILES.get(mood)
    search_terms = stylist_search_terms(latest_message)

    def score(product):
        product_text = f"{product['name']} {product.get('description', '')}".lower()
        score_value = sum(2 for term in search_terms if contains_stylist_term(product_text, term))
        if profile:
            score_value += sum(
                weight
                for keyword, weight in profile["keywords"].items()
                if contains_stylist_term(product_text, keyword)
            )
            score_value += profile["categories"].get(product["category"], 0)
        return score_value

    ranked_products = sorted(
        catalog,
        key=lambda product: (
            -score(product),
            product["price"],
            product["name"].casefold(),
        ),
    )[:3]
    if not ranked_products:
        if budget:
            reply = f"I couldn't find a piece under PKR {budget:,}. Try a higher budget."
        else:
            reply = "I couldn't find a matching piece. Try another jewellery type or style."
        return jsonify({"reply": reply, "products": []})

    if mood and budget:
        reply = f"Here are some {mood} pieces within your PKR {budget:,} budget:"
    elif mood:
        reply = f"Here are some pieces for a {mood} mood:"
    elif budget:
        reply = f"Here are some pieces within your PKR {budget:,} budget:"
    elif category:
        reply = f"Here are some {category} from our collection:"
    else:
        reply = "Here are a few pieces that may suit your request:"
    return jsonify(
        {
            "reply": reply,
            "products": [
                {
                    "name": product["name"],
                    "category": product["category"],
                    "price": product["price"],
                    "url": url_for("product_detail", product_id=product["id"]),
                }
                for product in ranked_products
            ],
        }
    )


STYLIST_CATEGORY_HINTS = {
    "pendants": ("pendant", "pendants", "necklace", "necklaces", "locket"),
    "rings": ("ring", "rings", "anguthi", "angoothi"),
    "bracelets": ("bracelet", "bracelets", "bangle", "bangles", "kada"),
    "earrings": ("earring", "earrings", "jhumka", "jhumkay", "bali"),
}
STYLIST_MOOD_HINTS = {
    "romantic": ("romantic", "love", "heart", "pearl", "rose", "soft", "date", "pyaar", "mohabbat"),
    "confident": ("confident", "bold", "statement", "royal", "strong"),
    "calm": ("calm", "simple", "minimal", "silver", "sakoon", "sukoon"),
    "joyful": ("joyful", "happy", "colorful", "khushi", "khush", "rang"),
    "festive": ("festive", "party", "wedding", "shaadi", "shadi", "celebration"),
    "everyday": ("everyday", "daily", "office", "comfortable", "rozana"),
}
STYLIST_STOPWORDS = {
    "a", "an", "and", "for", "find", "give", "i", "idea", "in", "me", "my",
    "of", "on", "piece", "please", "recommend", "show", "some", "suggest",
    "the", "to", "want", "with", "you",
}


def contains_stylist_term(text, term):
    return re.search(rf"\b{re.escape(term)}\b", text) is not None


def extract_stylist_budget(message):
    patterns = (
        r"\b(?:under|below|less than|up to|upto|within|budget(?:\s+(?:of|is))?|maximum|max)\s*(?:rs\.?|pkr|₨)?\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|hazar|hazaar)?\b",
        r"\b(?:rs\.?|pkr|₨)\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|hazar|hazaar)?\b",
        r"\b(\d[\d,]*(?:\.\d+)?)\s*(k|thousand|hazar|hazaar|rupees?|rupay|rupaye|tak)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, message, re.IGNORECASE)
        if match:
            amount = float(match.group(1).replace(",", ""))
            unit = (match.group(2) or "").lower()
            if unit in {"k", "thousand", "hazar", "hazaar"}:
                amount *= 1000
            return int(amount)
    return None


def detect_stylist_category(message):
    for category, hints in STYLIST_CATEGORY_HINTS.items():
        if any(contains_stylist_term(message, hint) for hint in hints):
            return category
    return None


def detect_stylist_mood(message):
    matches = [
        (sum(contains_stylist_term(message, hint) for hint in hints), mood)
        for mood, hints in STYLIST_MOOD_HINTS.items()
    ]
    score_value, mood = max(matches)
    return mood if score_value else None


def stylist_search_terms(message):
    category_words = {
        word for hints in STYLIST_CATEGORY_HINTS.values() for hint in hints for word in hint.split()
    }
    return {
        word
        for word in re.findall(r"[a-z]+", message)
        if len(word) > 2 and word not in STYLIST_STOPWORDS and word not in category_words
    }


@app.get("/admin")
def admin():
    csrf = session.setdefault("csrf_token", secrets.token_urlsafe(32))
    return render_template("admin.html", is_admin=bool(session.get("is_admin")), csrf_token=csrf)


@app.post("/admin/login")
@csrf_required
def admin_login():
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify({"error": "A JSON password is required"}), 400
    password = payload.get("password")
    configured_password = os.environ.get("ADMIN_PASSWORD")
    if not configured_password:
        return jsonify({"error": "Set ADMIN_PASSWORD in the server environment first"}), 503
    if not isinstance(password, str) or not hmac.compare_digest(password, configured_password):
        return jsonify({"error": "Incorrect admin password"}), 401
    session.clear()
    session["is_admin"] = True
    session["csrf_token"] = secrets.token_urlsafe(32)
    return jsonify({"csrf_token": session["csrf_token"]})


@app.post("/admin/logout")
@admin_required
@csrf_required
def admin_logout():
    session.clear()
    return jsonify({"status": "logged_out"})


@app.get("/api/admin/products")
@admin_required
def admin_products():
    try:
        return jsonify([serialize_product(item) for item in get_products()])
    except sqlite3.Error:
        app.logger.exception("Could not load admin product list")
        return jsonify({"error": "Product catalog is temporarily unavailable"}), 503


@app.post("/api/admin/products")
@admin_required
@csrf_required
def admin_create_product():
    product = valid_product_data(request.get_json(silent=True))
    if product is None:
        return jsonify({"error": "Check the product name, category, price, image, and description"}), 400
    product["id"] = new_id()
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            connection.execute(
                """
                INSERT INTO products (id, name, category, price, image, description)
                VALUES (:id, :name, :category, :price, :image, :description)
                """,
                product,
            )
        return jsonify(serialize_product(product)), 201
    except sqlite3.IntegrityError:
        return jsonify({"error": "A product with this name already exists in that category"}), 409
    except sqlite3.Error:
        app.logger.exception("Could not create product")
        return jsonify({"error": "Product could not be saved"}), 503


@app.put("/api/admin/products/<product_id>")
@admin_required
@csrf_required
def admin_update_product(product_id):
    if not valid_id(product_id):
        return jsonify({"error": "Invalid product ID"}), 400
    product = valid_product_data(request.get_json(silent=True))
    if product is None:
        return jsonify({"error": "Check the product name, category, price, image, and description"}), 400
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            result = connection.execute(
                """
                UPDATE products SET name = ?, category = ?, price = ?, image = ?,
                    description = ? WHERE id = ?
                """,
                (
                    product["name"],
                    product["category"],
                    product["price"],
                    product["image"],
                    product["description"],
                    product_id,
                ),
            )
        if result.rowcount == 0:
            return jsonify({"error": "Product not found"}), 404
        product["id"] = product_id
        return jsonify(serialize_product(product))
    except sqlite3.IntegrityError:
        return jsonify({"error": "A product with this name already exists in that category"}), 409
    except sqlite3.Error:
        app.logger.exception("Could not update product")
        return jsonify({"error": "Product could not be updated"}), 503


@app.delete("/api/admin/products/<product_id>")
@admin_required
@csrf_required
def admin_delete_product(product_id):
    if not valid_id(product_id):
        return jsonify({"error": "Invalid product ID"}), 400
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            result = connection.execute("DELETE FROM products WHERE id = ?", (product_id,))
        if result.rowcount == 0:
            return jsonify({"error": "Product not found"}), 404
        return jsonify({"status": "deleted"})
    except sqlite3.Error:
        app.logger.exception("Could not delete product")
        return jsonify({"error": "Product could not be deleted"}), 503


@app.get("/api/admin/orders")
@admin_required
def admin_orders():
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            rows = connection.execute(
                "SELECT * FROM orders ORDER BY created_at DESC LIMIT 200"
            ).fetchall()
        return jsonify(
            [
                {
                    "id": row["id"],
                    "customer": {
                        "name": row["customer_name"],
                        "phone": row["customer_phone"],
                        "address": row["customer_address"],
                    },
                    "items": json.loads(row["items_json"]),
                    "total": row["total"],
                    "currency": row["currency"],
                    "payment_method": row["payment_method"],
                    "status": row["status"],
                    "created_at": row["created_at"],
                }
                for row in rows
            ]
        )
    except sqlite3.Error:
        app.logger.exception("Could not load admin orders")
        return jsonify({"error": "Orders are temporarily unavailable"}), 503


@app.patch("/api/admin/orders/<order_id>")
@admin_required
@csrf_required
def admin_update_order(order_id):
    if not valid_id(order_id):
        return jsonify({"error": "Invalid order ID"}), 400
    payload = request.get_json(silent=True)
    status = payload.get("status") if isinstance(payload, dict) else None
    if not isinstance(status, str) or status not in ORDER_STATUSES:
        return jsonify({"error": "Choose a valid order status"}), 400
    try:
        with database_connection(app.config["DATABASE_PATH"]) as connection:
            result = connection.execute(
                "UPDATE orders SET status = ? WHERE id = ?", (status, order_id)
            )
        if result.rowcount == 0:
            return jsonify({"error": "Order not found"}), 404
        return jsonify({"id": order_id, "status": status})
    except sqlite3.Error:
        app.logger.exception("Could not update order status")
        return jsonify({"error": "Order could not be updated"}), 503


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "5000")),
        debug=os.environ.get("FLASK_DEBUG", "").lower() == "true",
    )
