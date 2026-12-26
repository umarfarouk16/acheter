"""
release.py — runs once per release on AWS, before the new version starts.

1. Creates one database and one login per service.
2. Creates or updates the store's tables.
3. Loads the demo catalogue if the shop is empty.
4. Uploads this version's CSS and JS to S3, in its own folder.

Safe to run again. Any failure exits with an error, which stops the release.
"""

import json, mimetypes, os, pathlib, re, sqlite3, tempfile

import pymysql

SERVICES = ("store", "payments", "orders", "warehouse", "notify")
SEED_TABLES = ("categories", "products", "customers", "orders", "order_items")


def create_logins():
    admin = json.loads(os.environ["DB_ADMIN"])
    conn = pymysql.connect(
        host=os.environ["MYSQL_HOST"], port=int(os.getenv("MYSQL_PORT") or 3306),
        user=admin["username"], password=admin["password"],
        ssl_ca=os.getenv("MYSQL_SSL_CA") or None, ssl_verify_identity=bool(os.getenv("MYSQL_SSL_CA")), autocommit=True)
    with conn, conn.cursor() as cur:
        for service in SERVICES:
            login = json.loads(os.environ[f"DB_{service.upper()}"])
            name = login["username"]
            if not re.fullmatch(r"[a-z_]+", name):
                raise ValueError(f"unexpected database login name for {service}")
            cur.execute(f"CREATE DATABASE IF NOT EXISTS `{name}` CHARACTER SET utf8mb4")
            cur.execute("CREATE USER IF NOT EXISTS %s@'%%' IDENTIFIED BY %s", (name, login["password"]))
            cur.execute("ALTER USER %s@'%%' IDENTIFIED BY %s", (name, login["password"]))
            cur.execute(f"GRANT ALL PRIVILEGES ON `{name}`.* TO %s@'%%'", (name,))
            print(f"login ready: {name}")


def create_store_tables():
    login = json.loads(os.environ["DB_STORE"])
    os.environ.update(MYSQL_USER=login["username"], MYSQL_PASSWORD=login["password"], MYSQL_DB=login["username"])
    # This task serves no visitors, so it gets no login or session secrets. As
    # "production", the store would refuse to start without them.
    os.environ["FLASK_ENV"] = "release"
    import app  # importing the store creates or updates its tables
    print("store tables ready")
    return app


def load_demo_catalogue(store):
    if store.query("SELECT id FROM products LIMIT 1"):
        print("catalogue already loaded")
        return
    import db_init
    with tempfile.TemporaryDirectory() as folder:
        db_init.DB_PATH = os.path.join(folder, "seed.db")
        db_init.init_db()
        seed = sqlite3.connect(db_init.DB_PATH)
        with store.transaction() as run:
            for table in SEED_TABLES:
                rows = seed.execute(f"SELECT * FROM {table}")
                columns = [c[0] for c in rows.description]
                sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join(['%s'] * len(columns))})"
                for row in rows.fetchall():
                    run(sql, row)
        seed.close()
    print("demo catalogue loaded")


def upload_static():
    bucket, release = os.getenv("S3_BUCKET"), os.getenv("RELEASE")
    if not bucket or not release:
        print("static upload skipped: no bucket set")
        return
    import boto3
    s3 = boto3.client("s3")
    root = pathlib.Path(__file__).parent / "static"
    files = [f for f in root.rglob("*") if f.is_file()]
    for f in files:
        s3.upload_file(str(f), bucket, f"static/{release}/{f.relative_to(root).as_posix()}", ExtraArgs={
            "ContentType": mimetypes.guess_type(f.name)[0] or "application/octet-stream",
            "CacheControl": "public, max-age=31536000, immutable"})
    print(f"uploaded {len(files)} static files for {release}")


if __name__ == "__main__":
    create_logins()
    load_demo_catalogue(create_store_tables())
    upload_static()
    print("release task finished")
