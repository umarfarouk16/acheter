"""
db_init.py — Creates the Acheter Electronics database with seed products.
Run: python3 db_init.py
"""

import sqlite3, os

DB_PATH = os.path.join(os.getenv("DATA_DIR") or os.path.dirname(__file__), "app.db")


def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    c.executescript("""
        PRAGMA foreign_keys = ON;

        CREATE TABLE IF NOT EXISTS categories (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL UNIQUE,
            description TEXT,
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS products (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            name         TEXT NOT NULL,
            description  TEXT,
            price        REAL NOT NULL CHECK(price >= 0),
            stock        INTEGER NOT NULL DEFAULT 0,
            category_id  INTEGER REFERENCES categories(id) ON DELETE SET NULL,
            sku          TEXT UNIQUE,
            image_url    TEXT,
            video_url    TEXT,
            created_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at   DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS customers (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            name       TEXT NOT NULL,
            email      TEXT NOT NULL UNIQUE,
            phone      TEXT,
            address    TEXT,
            avatar_url TEXT,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS orders (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            status      TEXT NOT NULL DEFAULT 'pending'
                            CHECK(status IN ('pending','confirmed','processing','shipped','delivered','cancelled')),
            total       REAL NOT NULL DEFAULT 0,
            notes       TEXT,
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at  DATETIME DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS order_items (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id   INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            product_id INTEGER NOT NULL REFERENCES products(id),
            quantity   INTEGER NOT NULL CHECK(quantity > 0),
            unit_price REAL NOT NULL,
            UNIQUE(order_id, product_id)
        );

        CREATE TABLE IF NOT EXISTS documents (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            title       TEXT NOT NULL,
            content     TEXT,
            doc_type    TEXT DEFAULT 'note'
                            CHECK(doc_type IN ('note','invoice','return','complaint','other')),
            file_url    TEXT,
            order_id    INTEGER REFERENCES orders(id),
            product_id  INTEGER REFERENCES products(id),
            created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
        );
    """)

    # ── Categories ────────────────────────────────────────────────────────────
    c.executemany("INSERT OR IGNORE INTO categories (name, description) VALUES (?,?)", [
        ("Smartphones",   "Latest flagship and mid-range smartphones"),
        ("Laptops",       "Ultrabooks, MacBooks, and professional laptops"),
        ("Audio",         "Headphones, earbuds, and speakers"),
        ("Tablets",       "iPads, Android tablets, and e-readers"),
        ("TVs & Displays","4K and 8K smart TVs and monitors"),
        ("Gaming",        "Consoles, controllers, and gaming accessories"),
        ("Drones",        "Consumer and professional drones"),
        ("Wearables",     "Smartwatches and fitness trackers"),
    ])

    # ── Products ──────────────────────────────────────────────────────────────
    c.executemany(
        "INSERT OR IGNORE INTO products (name,description,price,stock,category_id,sku,image_url) VALUES (?,?,?,?,?,?,?)",
        [
            (
                "iPhone 16 Pro",
                "Apple's most advanced iPhone yet. Features the A18 Pro chip, a 48MP camera system "
                "with 5x optical zoom, ProMotion 120Hz Super Retina XDR display, and all-day battery life. "
                "Available in Black Titanium, White Titanium, Natural Titanium, and Desert Titanium.",
                999.99, 25, 1, "ACH-001",
                "https://images.unsplash.com/photo-1510557880182-3d4d3cba35a5?w=600"
            ),
            (
                "MacBook Air M3 13\"",
                "Supercharged by the Apple M3 chip. Incredibly thin and light at just 2.7 pounds, "
                "with up to 18 hours of battery life, a stunning Liquid Retina display, and MagSafe charging. "
                "Perfect for work, creativity, and everything in between.",
                1299.99, 15, 2, "ACH-002",
                "https://images.unsplash.com/photo-1517336714731-489689fd1ca8?w=600"
            ),
            (
                "Sony WH-1000XM5 Headphones",
                "Industry-leading noise cancelling headphones with 30-hour battery life. Eight microphones "
                "and two processors deliver best-in-class call quality. Foldable design and ultra-soft "
                "ear cushions for all-day comfort.",
                349.99, 40, 3, "ACH-003",
                "https://images.unsplash.com/photo-1546435770-a3e426bf472b?w=600"
            ),
            (
                "iPad Pro 11\" M4",
                "The thinnest Apple product ever, powered by the M4 chip. Features an Ultra Retina XDR "
                "tandem OLED display, Apple Pencil Pro support, and all-day battery. The most powerful "
                "iPad ever made — it's also a pro computer.",
                799.99, 20, 4, "ACH-004",
                "https://images.unsplash.com/photo-1544244015-0df4b3ffc6b0?w=600"
            ),
            (
                "Samsung 55\" 4K QLED TV",
                "Experience vivid colors and deep contrast with Quantum Dot technology. Quantum HDR+ "
                "delivers stunning brightness and detail. Smart TV powered by Tizen OS with built-in "
                "streaming services. Object Tracking Sound for immersive audio.",
                899.99, 10, 5, "ACH-005",
                "https://images.unsplash.com/photo-1593784991095-a205069470b6?w=600"
            ),
            (
                "PlayStation 5 Slim",
                "Experience lightning-fast loading with an ultra-high speed SSD, deeper immersion with "
                "support for haptic feedback, adaptive triggers and 3D Audio. The PS5 Slim is 30% smaller "
                "than the original. Play the best PS5 games.",
                449.99, 30, 6, "ACH-006",
                "https://images.unsplash.com/photo-1607853202273-797f1c22a38e?w=600"
            ),
            (
                "DJI Mini 4 Pro Drone",
                "Under 249g. Omnidirectional obstacle sensing. Shoots 4K/60fps video and 48MP photos. "
                "Up to 34 minutes of flight time, 20km transmission range, and intelligent flight modes. "
                "The most capable Mini series drone ever made.",
                759.99, 12, 7, "ACH-007",
                "https://images.unsplash.com/photo-1473968512647-3e447244af8f?w=600"
            ),
            (
                "Apple Watch Series 10",
                "The thinnest Apple Watch ever. The largest Apple Watch display ever. Sleep apnea "
                "notifications, advanced health sensors including ECG and blood oxygen, and up to 18 hours "
                "of battery life. Fast charging — 80% in 30 minutes.",
                399.99, 35, 8, "ACH-008",
                "https://images.unsplash.com/photo-1546868871-7041f2a55e12?w=600"
            ),
        ]
    )

    # ── Sample customers ──────────────────────────────────────────────────────
    c.executemany("INSERT OR IGNORE INTO customers (name,email) VALUES (?,?)", [
        ("Alex Chen",         "alex.chen@example.com"),
        ("Jordan Smith",      "jordan.smith@example.com"),
        ("Taylor Williams",   "taylor.williams@example.com"),
        ("Morgan Davis",      "morgan.davis@example.com"),
        ("Casey Brown",       "casey.brown@example.com"),
        ("Riley Johnson",     "riley.johnson@example.com"),
        ("Cameron Wilson",    "cameron.wilson@example.com"),
        ("Dakota Martinez",   "dakota.martinez@example.com"),
        ("Avery Thompson",    "avery.thompson@example.com"),
        ("Quinn Anderson",    "quinn.anderson@example.com"),
    ])

    # ── Sample orders ─────────────────────────────────────────────────────────
    c.executemany("INSERT OR IGNORE INTO orders (customer_id,status,total,notes) VALUES (?,?,?,?)", [
        (1, "delivered", 1349.98, "iPhone + AirPods"),
        (2, "shipped",   1299.99, None),
        (3, "processing", 449.99, "Birthday gift — please include gift receipt"),
        (4, "confirmed",  759.99, None),
    ])

    c.executemany("INSERT OR IGNORE INTO order_items (order_id,product_id,quantity,unit_price) VALUES (?,?,?,?)", [
        (1, 1, 1, 999.99), (1, 3, 1, 349.99),
        (2, 2, 1, 1299.99),
        (3, 6, 1, 449.99),
        (4, 7, 1, 759.99),
    ])

    conn.commit()
    conn.close()
    print(f"  Acheter database ready → {DB_PATH}")
    print(f"    8 electronics products seeded")


if __name__ == "__main__":
    init_db()
