"""النسخ الاحتياطي والاستعادة لقاعدة SQLite والتصدير التلقائي عند الإقفال."""
import datetime
import os
import pathlib
import re
import sqlite3
import tempfile
import time

from .errors import ApiError, bad

_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.-]+\.db$")
_REQUIRED_TABLES = frozenset({
    "settings", "users", "denominations", "months", "month_prices",
    "month_finance", "opening_balances", "print_batches", "card_adjustments",
    "month_counts", "retailers", "retailer_moves", "expense_categories",
    "expenses", "month_close_lines", "month_close_summary", "audit_log",
})


def _validate_sqlite(path):
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        res = conn.execute("PRAGMA integrity_check").fetchone()
        if not res or res[0] != "ok":
            raise bad("ملف النسخة الاحتياطية تالف (فشل فحص السلامة)", "corrupt_backup")
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        missing = _REQUIRED_TABLES - tables
        if missing:
            raise bad("الملف لا يطابق بنية قاعدة بيانات شبكة سبأ", "invalid_backup_schema")
    except sqlite3.DatabaseError as exc:
        raise bad("الملف ليس قاعدة بيانات SQLite صالحة", "invalid_sqlite") from exc
    finally:
        conn.close()


def create_backup(db_path, backup_dir, tag="manual", keep_days=None):
    db_path = pathlib.Path(db_path)
    if not db_path.exists():
        raise ApiError(404, "قاعدة البيانات غير موجودة بعد", "db_missing")
    backup_dir = pathlib.Path(backup_dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    safe_tag = re.sub(r"[^A-Za-z0-9_-]", "", tag or "manual") or "manual"
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = backup_dir / f"saba_{safe_tag}_{stamp}.db"
    idx = 1
    while dest.exists():
        dest = backup_dir / f"saba_{safe_tag}_{stamp}_{idx}.db"
        idx += 1

    src = sqlite3.connect(str(db_path), timeout=30)
    dst = sqlite3.connect(str(dest), timeout=30)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    try:
        _validate_sqlite(dest)
    except Exception:
        dest.unlink(missing_ok=True)
        raise

    if keep_days is not None and keep_days > 0:
        prune_daily_backups(backup_dir, keep_days)

    st = dest.stat()
    return {
        "filename": dest.name,
        "path": str(dest),
        "size": st.st_size,
        "created_at": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "tag": safe_tag,
    }


def prune_daily_backups(backup_dir, keep_days=30, min_keep=3):
    backup_dir = pathlib.Path(backup_dir)
    if not backup_dir.exists():
        return []
    cutoff = time.time() - int(keep_days) * 86400
    dailies = sorted(backup_dir.glob("saba_daily_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = []
    for p in dailies[min_keep:]:
        if p.stat().st_mtime < cutoff:
            p.unlink(missing_ok=True)
            removed.append(p.name)
    return removed


def list_backups(backup_dir):
    backup_dir = pathlib.Path(backup_dir)
    if not backup_dir.exists():
        return []
    files = sorted(
        (p for p in backup_dir.iterdir() if p.is_file() and p.suffix == ".db"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    out = []
    for p in files:
        st = p.stat()
        parts = p.stem.split("_")
        tag = parts[1] if len(parts) >= 3 and parts[0] == "saba" else "other"
        out.append({
            "filename": p.name,
            "size": st.st_size,
            "created_at": datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "tag": tag,
        })
    return out


def safe_backup_path(backup_dir, filename):
    if not isinstance(filename, str) or not _SAFE_NAME.fullmatch(filename):
        raise bad("اسم ملف النسخة غير صالح")
    p = (pathlib.Path(backup_dir) / filename).resolve()
    base = pathlib.Path(backup_dir).resolve()
    if p.parent != base or not p.is_file():
        raise ApiError(404, "النسخة الاحتياطية غير موجودة", "backup_not_found")
    return p


def snapshot_bytes(db_path):
    """ينشئ لقطة متسقة من قاعدة البيانات ويرجع بايتاتها دون إبقاء ملف مؤقت."""
    db_path = pathlib.Path(db_path)
    if not db_path.exists():
        raise ApiError(404, "قاعدة البيانات غير موجودة بعد", "db_missing")
    fd, tmp_name = tempfile.mkstemp(prefix="saba_dl_", suffix=".db")
    os.close(fd)
    tmp_path = pathlib.Path(tmp_name)
    try:
        src = sqlite3.connect(str(db_path), timeout=30)
        dst = sqlite3.connect(str(tmp_path), timeout=30)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)


def restore_from_file(src_path, db_path, backup_dir=None):
    src_path = pathlib.Path(src_path)
    db_path = pathlib.Path(db_path)
    if not src_path.is_file():
        raise ApiError(404, "ملف النسخة الاحتياطية غير موجود")
    _validate_sqlite(src_path)

    safety = None
    if db_path.exists() and backup_dir is not None:
        safety = create_backup(db_path, backup_dir, tag="pre_restore")

    db_path.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(src_path), timeout=30)
    dst = sqlite3.connect(str(db_path), timeout=30)
    try:
        src.backup(dst)
        dst.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        dst.close()
        src.close()
    return {"ok": True, "pre_restore_backup": safety["filename"] if safety else None}


def restore_from_bytes(data, db_path, backup_dir=None):
    if not data or len(data) < 100 or not data[:16].startswith(b"SQLite format 3\x00"):
        raise bad("الملف المرفوع ليس قاعدة بيانات SQLite صالحة", "invalid_sqlite")
    fd, tmp_name = tempfile.mkstemp(prefix="saba_restore_", suffix=".db")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        return restore_from_file(tmp_name, db_path, backup_dir=backup_dir)
    finally:
        pathlib.Path(tmp_name).unlink(missing_ok=True)


def save_month_close_csv(csv_data, backup_dir, year, month):
    exports_dir = pathlib.Path(backup_dir) / "exports"
    exports_dir.mkdir(parents=True, exist_ok=True)
    target = exports_dir / f"saba_{year:04d}_{month:02d}.csv"
    target.write_bytes(csv_data)
    return str(target)
