"""الاتصال بقاعدة SQLite والمعاملات وتهيئة القاعدة من البيانات المبدئية."""
import contextlib
import datetime
import json
import os
import pathlib
import secrets
import sqlite3

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCHEMA = pathlib.Path(__file__).with_name("schema.sql")
DEFAULTS = ROOT / "data" / "defaults.json"


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def connect(db_path):
    conn = sqlite3.connect(str(db_path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


@contextlib.contextmanager
def tx(conn):
    """معاملة كتابة: كل شيء أو لا شيء."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def load_defaults(path=None):
    with open(path or DEFAULTS, encoding="utf-8") as f:
        return json.load(f)


def get_setting(conn, key, default=None):
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(conn, key, value):
    conn.execute(
        "INSERT INTO settings(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def init_db(conn, defaults=None, admin_password=None):
    """تهيئة القاعدة من الصفر وتعبئتها من defaults.json. تُرجع كلمة مرور المدير إن أُنشئ."""
    from . import auth  # تفادي الاستيراد الدائري

    defaults = defaults or load_defaults()
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    created_pw = None
    with tx(conn):
        if conn.execute("SELECT COUNT(*) c FROM denominations").fetchone()["c"] == 0:
            for i, d in enumerate(defaults["denominations"], 1):
                conn.execute(
                    "INSERT INTO denominations(value_yer,label,active,sort) VALUES(?,?,1,?)",
                    (d["value"], d["label"], i),
                )
        if conn.execute("SELECT COUNT(*) c FROM expense_categories").fetchone()["c"] == 0:
            for name in defaults["expense_categories"]:
                conn.execute("INSERT INTO expense_categories(name) VALUES(?)", (name,))
        for k, v in defaults["settings"].items():
            if get_setting(conn, k) is None:
                set_setting(conn, k, v)
        if get_setting(conn, "network_name") is None:
            set_setting(conn, "network_name", defaults["network_name"])
        if conn.execute("SELECT COUNT(*) c FROM partners").fetchone()["c"] == 0:
            names = defaults["partners"]
            for n in names:
                conn.execute(
                    "INSERT INTO partners(name,share_pct,active) VALUES(?,?,1)",
                    (n, round(100 / len(names), 2)),
                )
        if conn.execute("SELECT COUNT(*) c FROM retailers WHERE is_direct=1").fetchone()["c"] == 0:
            conn.execute(
                "INSERT INTO retailers(name,active,is_direct) VALUES(?,1,1)",
                (defaults["direct_retailer"],),
            )
        if conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"] == 0:
            pw = admin_password or os.environ.get("SABA_ADMIN_PASSWORD")
            generated = False
            if not pw:
                pw = secrets.token_urlsafe(9)
                generated = True
            auth.create_user(conn, "admin", "المدير", "admin", pw, must_change=generated)
            created_pw = pw if generated else None
    return created_pw
