"""نقطة التشغيل لنظام حسابات شبكة سبأ: serve / backup / restore / reset-password."""
import argparse
import os
import pathlib
import sys

from saba import auth, backup, db, server

ROOT = pathlib.Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "data" / "saba.db"
DEFAULT_BACKUPS = ROOT / "backups"


def _db_path(args):
    return pathlib.Path(args.db or os.environ.get("SABA_DB_PATH") or DEFAULT_DB)


def _backup_dir(args):
    return pathlib.Path(args.backup_dir or os.environ.get("SABA_BACKUP_DIR") or DEFAULT_BACKUPS)


def cmd_serve(args):
    db_path = _db_path(args)
    backup_dir = _backup_dir(args)
    srv = server.create_server(db_path, host=args.host, port=args.port, backup_dir=backup_dir)
    actual_host, actual_port = srv.server_address
    print(f"نظام حسابات شبكة سبأ يعمل على: http://{actual_host}:{actual_port}")
    print(f"قاعدة البيانات: {db_path}")
    print(f"النسخ الاحتياطية: {backup_dir}")
    if srv.generated_password:
        print("=" * 56)
        print("تم إنشاء حساب المدير لأول مرة:")
        print("  اسم المستخدم: admin")
        print(f"  كلمة المرور المؤقتة: {srv.generated_password}")
        print("  (سيُطلب منك تغييرها عند أول دخول)")
        print("=" * 56)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nتم إيقاف الخادم.")
    finally:
        srv.stop_event.set()
        srv.server_close()


def cmd_backup(args):
    db_path = _db_path(args)
    backup_dir = _backup_dir(args)
    conn = db.connect(db_path)
    try:
        keep = int(db.get_setting(conn, "backup_keep_days", "30"))
    finally:
        conn.close()
    info = backup.create_backup(db_path, backup_dir, tag=args.tag, keep_days=keep)
    print(f"تم إنشاء النسخة الاحتياطية: {info['path']} ({info['size']:,} بايت)")


def cmd_restore(args):
    db_path = _db_path(args)
    backup_dir = _backup_dir(args)
    res = backup.restore_from_file(args.file, db_path, backup_dir=backup_dir)
    print(f"تمت الاستعادة إلى {db_path} بنجاح.")
    if res.get("pre_restore_backup"):
        print(f"نسخة الأمان قبل الاستعادة: {res['pre_restore_backup']}")


def cmd_reset_password(args):
    db_path = _db_path(args)
    conn = db.connect(db_path)
    try:
        row = conn.execute("SELECT id FROM users WHERE username=?", (args.username,)).fetchone()
        if not row:
            print(f"المستخدم {args.username} غير موجود", file=sys.stderr)
            return 1
        with db.tx(conn):
            auth.set_password(conn, row["id"], args.password, must_change=False)
            auth.destroy_user_sessions(conn, row["id"])
        print(f"تم تعيين كلمة المرور للمستخدم {args.username}.")
    finally:
        conn.close()
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description="نظام حسابات شبكة سبأ")
    p.add_argument("--db", help="مسار قاعدة البيانات SQLite")
    p.add_argument("--backup-dir", help="مجلد حفظ النسخ الاحتياطية")
    sub = p.add_subparsers(dest="cmd")

    ps = sub.add_parser("serve", help="تشغيل خادم الويب")
    ps.add_argument("--host", default=os.environ.get("SABA_HOST", "127.0.0.1"))
    ps.add_argument("--port", type=int, default=int(os.environ.get("SABA_PORT", "8000")))

    pb = sub.add_parser("backup", help="إنشاء نسخة احتياطية فورية")
    pb.add_argument("--tag", default="manual")

    pr = sub.add_parser("restore", help="استعادة نسخة احتياطية من ملف")
    pr.add_argument("file", help="مسار ملف .db")

    pp = sub.add_parser("reset-password", help="إعادة تعيين كلمة مرور مستخدم")
    pp.add_argument("username")
    pp.add_argument("password")

    args = p.parse_args(argv)
    if args.cmd in (None, "serve"):
        if not hasattr(args, "host"):
            args.host = os.environ.get("SABA_HOST", "127.0.0.1")
            args.port = int(os.environ.get("SABA_PORT", "8000"))
        return cmd_serve(args) or 0
    if args.cmd == "backup":
        return cmd_backup(args) or 0
    if args.cmd == "restore":
        return cmd_restore(args) or 0
    if args.cmd == "reset-password":
        return cmd_reset_password(args) or 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
