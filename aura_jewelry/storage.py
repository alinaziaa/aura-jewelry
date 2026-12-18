import os
import sqlite3
from contextlib import contextmanager


DEFAULT_DATABASE_PATH = os.environ.get(
    "DATABASE_PATH",
    os.path.join(os.path.dirname(__file__), "instance", "aura_jewelry.sqlite3"),
)


@contextmanager
def database_connection(path=DEFAULT_DATABASE_PATH):
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    connection = sqlite3.connect(path, timeout=15)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def initialize_database(path=DEFAULT_DATABASE_PATH):
    with database_connection(path) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS products (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                price INTEGER NOT NULL CHECK (price > 0),
                image TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                UNIQUE (category, name)
            );
            CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                password_hash TEXT NOT NULL,
                wishlist_json TEXT NOT NULL DEFAULT '[]',
                preferred_mood TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL REFERENCES users(id),
                customer_name TEXT NOT NULL,
                customer_phone TEXT NOT NULL,
                customer_address TEXT NOT NULL,
                items_json TEXT NOT NULL,
                total INTEGER NOT NULL CHECK (total >= 0),
                currency TEXT NOT NULL DEFAULT 'PKR',
                payment_method TEXT NOT NULL DEFAULT 'cash_on_delivery',
                status TEXT NOT NULL DEFAULT 'new',
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS orders_user_created
                ON orders (user_id, created_at DESC);
            """
        )
