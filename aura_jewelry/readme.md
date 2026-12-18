# AURA Jewelry Store

AURA is a Flask storefront using **SQLite**, which is included with Python. You do not need to install or run MongoDB or any separate database server. Accounts, products, wishlists, and COD orders are saved in a local SQLite file.

## Features

- A branded welcome page leads visitors to sign in or create an account; passwords are securely hashed.
- Separate pages for the storefront, collections, product details, mood edits, wishlist, bag, checkout, account, and order history.
- Choose Romantic, Confident, Calm, Joyful, Festive, or Everyday; recommendations are matched against the catalog and can be filtered by budget.
- Search and browse pendants, rings, bracelets, and earrings.
- Account-based wishlist and browser-saved shopping bag.
- COD orders with server-verified catalog prices.
- Free local product stylist matching mood, occasion, jewellery type, and budget without an API key or payment.
- Password-protected `/admin` to manage products and order status.

## Run locally (Windows)

From the `aura_jewelry` project folder, run:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
```

`Copy-Item` is a first-time setup command; if `.env` already exists, do not overwrite it. Set `ADMIN_PASSWORD` in `.env`. The local product stylist, shop, sign-in, and mood matcher do not need an external AI key or payment.

Load the sample jewelry products:

```powershell
.\.venv\Scripts\python.exe database_seed.py
```

Start the store:

```powershell
.\.venv\Scripts\python.exe app.py
```

Open `http://127.0.0.1:5000`. The app creates `instance/aura_jewelry.sqlite3` automatically. `/health` confirms the local database is ready; `/admin` is for store management.

The seed command safely updates the sample products without deleting existing ones. `database_seed.py --replace` deletes the current product list first; only use it if you intentionally want to reset the catalog.

### Optional settings

- `DATABASE_PATH`: where SQLite stores data. Defaults to `instance/aura_jewelry.sqlite3`.
- `SESSION_SECRET`: stable, long random value for signed-in sessions.
- `ADMIN_PASSWORD`: password for `/admin`.
- `STORE_EMAIL`, `STORE_PHONE`, `STORE_ADDRESS`: real customer support details.
- `COOKIE_SECURE`: set `true` behind production HTTPS; keep `false` for local HTTP.

## Deploy

The included Render configuration uses the free web-service plan and loads the sample catalog when the service starts. Its filesystem is temporary: customer accounts, wishlists, and orders may be lost after a restart or redeploy. Use persistent storage and configure `DATABASE_PATH` if this becomes a production store. Set `ADMIN_PASSWORD` and real store contact information in Render's environment settings.

Never commit `.env` or share API keys. Before launch, replace sample contact details, verify prices and product imagery, and publish shipping, privacy, returns, and terms information.

## Payment

Checkout currently supports **Cash on Delivery only**. Card/mobile-wallet payments, email notifications, and carrier tracking integrations require separate provider accounts and are not enabled.
