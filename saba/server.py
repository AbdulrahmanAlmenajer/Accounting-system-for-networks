"""خادم HTTP وواجهة REST لنظام حسابات شبكة سبأ (مكتبة بايثون القياسية فقط)."""
import datetime
import http.cookies
import http.server
import json
import mimetypes
import pathlib
import re
import threading
import urllib.parse

from . import auth, backup, db, engine as E, reports as R, services as S
from .errors import ApiError, bad, forbidden, not_found, unauthorized

MAX_JSON_BODY = 2 * 1024 * 1024
MAX_BACKUP_BODY = 64 * 1024 * 1024
SESSION_COOKIE = "saba_session"


class _RWLock:
    """قفل متعدد القراء/كاتب واحد: يسمح بطلبات متزامنة ويحمي الاستعادة على ويندوز."""

    def __init__(self):
        self._cond = threading.Condition()
        self._readers = 0
        self._writer = False

    def acquire_read(self):
        with self._cond:
            while self._writer:
                self._cond.wait()
            self._readers += 1

    def release_read(self):
        with self._cond:
            self._readers -= 1
            if self._readers == 0:
                self._cond.notify_all()

    def acquire_write(self):
        with self._cond:
            while self._writer or self._readers > 0:
                self._cond.wait()
            self._writer = True

    def release_write(self):
        with self._cond:
            self._writer = False
            self._cond.notify_all()


class SabaApp:
    def __init__(self, db_path, backup_dir=None, static_dir=None, defaults_path=None):
        root = db.ROOT
        self.db_path = pathlib.Path(db_path)
        self.backup_dir = pathlib.Path(backup_dir or (root / "backups"))
        self.static_dir = pathlib.Path(static_dir or (root / "static"))
        self.defaults_path = pathlib.Path(defaults_path or db.DEFAULTS)
        self.throttle = auth.LoginThrottle()
        self.rwlock = _RWLock()

    def conn(self):
        return db.connect(self.db_path)

    def load_defaults(self):
        return db.load_defaults(self.defaults_path)


def _match(path, pattern):
    m = re.fullmatch(pattern, path)
    return m.groups() if m else None


class SabaHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "SabaAccounting/1.0"

    def log_message(self, fmt, *args):
        if getattr(self.server, "quiet", False):
            return
        super().log_message(fmt, *args)

    @property
    def app(self):
        return self.server.app

    def _security_headers(self, is_api=False):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'",
        )
        if is_api:
            self.send_header("Cache-Control", "no-store")

    def _send_bytes(self, status, data, content_type, extra_headers=None, is_api=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self._security_headers(is_api=is_api)
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8", extra_headers, is_api=True)

    def _read_body(self, limit=MAX_JSON_BODY):
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return b""
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise bad("ترويسة Content-Length غير صالحة") from exc
        if length < 0 or length > limit:
            raise ApiError(413, "حجم الطلب يتجاوز الحد المسموح", "payload_too_large")
        return self.rfile.read(length) if length else b""

    def _read_json(self):
        raw = self._read_body(MAX_JSON_BODY)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise bad("صيغة JSON غير صالحة") from exc
        if not isinstance(data, dict):
            raise bad("يجب أن يكون جسم الطلب كائن JSON")
        return data

    def _session_token(self):
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return None
        c = http.cookies.SimpleCookie()
        try:
            c.load(raw_cookie)
        except http.cookies.CookieError:
            return None
        m = c.get(SESSION_COOKIE)
        return m.value if m else None

    def _cookie_header(self, token, clear=False):
        if clear:
            return f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"
        secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
        return f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; Max-Age={auth.SESSION_HOURS * 3600}{secure}"

    def _check_csrf(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        if origin and host:
            parsed = urllib.parse.urlparse(origin)
            if parsed.netloc and parsed.netloc != host:
                raise forbidden("طلب مرفوض (اختلاف المصدر)", "csrf_origin")
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        xrw = self.headers.get("X-Requested-With", "")
        if ctype != "application/json" and xrw != "XMLHttpRequest":
            raise forbidden("ترويسة الحماية مفقودة", "csrf_header")

    def _client_ip(self):
        return self.client_address[0] if self.client_address else "local"

    def _require_auth(self, conn, allow_must_change=False):
        user = auth.session_user(conn, self._session_token())
        if not user:
            raise unauthorized()
        if user["must_change"] and not allow_must_change:
            raise ApiError(403, "يجب تغيير كلمة المرور الافتراضية أولاً", "must_change_password")
        return user

    def _require_admin(self, conn):
        user = self._require_auth(conn)
        if user["role"] != "admin":
            raise forbidden("هذا الإجراء للمدير فقط")
        return user

    def _serve_static(self, path):
        if path in ("", "/"):
            rel = "index.html"
        elif path == "/favicon.ico":
            svg = (
                b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
                b'<rect width="64" height="64" rx="14" fill="#174a3c"/>'
                b'<text x="50%" y="54%" dominant-baseline="middle" text-anchor="middle" '
                b'fill="#f7f4ec" font-family="sans-serif" font-size="32" font-weight="bold">\xd8\xb3</text></svg>'
            )
            self._send_bytes(200, svg, "image/svg+xml")
            return
        elif path.startswith("/static/"):
            rel = path[len("/static/"):]
        else:
            raise not_found("المسار غير موجود")
        target = (self.app.static_dir / rel).resolve()
        base = self.app.static_dir.resolve()
        if target != base and base not in target.parents:
            raise forbidden("وصول مرفوض")
        if not target.is_file():
            raise not_found("الملف غير موجود")
        ctype, _ = mimetypes.guess_type(str(target))
        if target.suffix == ".js":
            ctype = "application/javascript; charset=utf-8"
        elif target.suffix in (".html", ".css", ".svg", ".json"):
            ctype = f"{ctype or 'text/plain'}; charset=utf-8"
        self._send_bytes(200, target.read_bytes(), ctype or "application/octet-stream")

    def do_GET(self):
        self._dispatch("GET")

    def do_HEAD(self):
        self._dispatch("HEAD")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
        is_api = path.startswith("/api/")

        try:
            if not is_api:
                if method not in ("GET", "HEAD"):
                    raise ApiError(405, "الطريقة غير مدعومة")
                self._serve_static(path)
                return

            if method in ("POST", "PUT", "PATCH", "DELETE"):
                self._check_csrf()

            # استعادة القاعدة تحتاج قفلاً حصرياً لتجنب قفل الملف على ويندوز
            if method == "POST" and path == "/api/backups/restore":
                self._handle_restore()
                return

            self.app.rwlock.acquire_read()
            try:
                conn = self.app.conn()
                try:
                    self._handle_api(method, path, qs, conn)
                finally:
                    conn.close()
            finally:
                self.app.rwlock.release_read()
        except ApiError as e:
            self._send_json(e.status, e.to_dict())
        except Exception as e:
            self._send_json(500, {"error": f"خطأ داخلي في الخادم: {e}", "code": "internal_error"})

    def _q_int(self, qs, name, default=None):
        vals = qs.get(name)
        if not vals:
            return default
        try:
            return int(vals[0])
        except ValueError as exc:
            raise bad(f"المعامل {name} غير صالح") from exc

    def _handle_restore(self):
        raw = self._read_body(MAX_BACKUP_BODY)
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        self.app.rwlock.acquire_write()
        try:
            conn = self.app.conn()
            try:
                user = self._require_admin(conn)
            finally:
                conn.close()

            if ctype == "application/json":
                try:
                    data = json.loads(raw.decode("utf-8")) if raw else {}
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise bad("صيغة JSON غير صالحة") from exc
                src = backup.safe_backup_path(self.app.backup_dir, data.get("filename"))
                res = backup.restore_from_file(src, self.app.db_path, self.app.backup_dir)
                detail = {"source": "file", "filename": src.name}
            else:
                res = backup.restore_from_bytes(raw, self.app.db_path, self.app.backup_dir)
                detail = {"source": "upload", "bytes": len(raw)}

            conn = self.app.conn()
            try:
                with db.tx(conn):
                    S.audit(conn, user, "backup", None, "restore", after=detail)
            finally:
                conn.close()
            self._send_json(200, res)
        finally:
            self.app.rwlock.release_write()

    def _handle_api(self, method, path, qs, conn):
        # ---------------- المصادقة ----------------
        if method == "GET" and path == "/api/me":
            user = auth.session_user(conn, self._session_token())
            if not user:
                return self._send_json(200, {"authenticated": False})
            return self._send_json(200, {
                "authenticated": True,
                "user": user,
                "setup_required": E.last_month(conn) is None,
                "network_name": db.get_setting(conn, "network_name", "شبكة سبأ"),
            })

        if method == "POST" and path == "/api/login":
            data = self._read_json()
            username = (data.get("username") or "").strip()
            password = data.get("password") or ""
            key = f"{username.lower()}:{self._client_ip()}"
            wait_s = self.app.throttle.blocked_for(key)
            if wait_s:
                raise ApiError(429, f"محاولات دخول متكررة: انتظر {wait_s} ثانية", "throttled", {"retry_after": wait_s})
            user = auth.authenticate(conn, username, password)
            if not user:
                self.app.throttle.failure(key)
                raise ApiError(401, "اسم المستخدم أو كلمة المرور غير صحيحة", "invalid_credentials")
            self.app.throttle.success(key)
            with db.tx(conn):
                token = auth.create_session(conn, user["id"])
            clean_user = {k: user[k] for k in ("id", "username", "name", "role", "must_change")}
            return self._send_json(
                200,
                {
                    "user": clean_user,
                    "setup_required": E.last_month(conn) is None,
                    "network_name": db.get_setting(conn, "network_name", "شبكة سبأ"),
                },
                extra_headers=[("Set-Cookie", self._cookie_header(token))],
            )

        if method == "POST" and path == "/api/logout":
            token = self._session_token()
            if token:
                with db.tx(conn):
                    auth.destroy_session(conn, token)
            return self._send_json(200, {"ok": True}, extra_headers=[("Set-Cookie", self._cookie_header("", clear=True))])

        if method == "POST" and path == "/api/me/password":
            user = self._require_auth(conn, allow_must_change=True)
            data = self._read_json()
            return self._send_json(200, S.change_own_password(conn, user, data.get("old_password", ""), data.get("new_password", "")))

        # ---------------- نقطة التمهيد ----------------
        if method == "GET" and path == "/api/bootstrap":
            self._require_auth(conn)
            defaults = self.app.load_defaults()
            months = E.list_months(conn)
            om = E.open_month(conn)
            return self._send_json(200, {
                "setup_required": not months,
                "network_name": db.get_setting(conn, "network_name", defaults.get("network_name", "شبكة سبأ")),
                "denominations": E.denominations(conn),
                "default_prices": defaults.get("default_prices", {}),
                "expense_categories": [dict(r) for r in conn.execute("SELECT * FROM expense_categories ORDER BY id")],
                "partners": [dict(r) for r in conn.execute("SELECT * FROM partners ORDER BY id")],
                "settings": {k: db.get_setting(conn, k) for k in S._SETTING_RULES},
                "months": [{"id": m["id"], "year": m["year"], "month": m["month"], "status": m["status"],
                            "label": R.month_label(m), "cutoff_date": m["cutoff_date"]} for m in months],
                "open_month": {**om, "label": R.month_label(om)} if om else None,
            })

        # ---------------- الإعداد والافتتاحي ----------------
        if method == "POST" and path == "/api/setup":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.setup(conn, user, d.get("year"), d.get("month"), d.get("as_of"), d.get("hand"), d.get("prices")))

        if method == "GET" and path == "/api/opening":
            self._require_auth(conn)
            first = E.first_month(conn)
            rows = {r["denomination_id"]: r["hand_qty"] for r in conn.execute("SELECT * FROM opening_balances")}
            as_of = conn.execute("SELECT MIN(as_of) a FROM opening_balances").fetchone()["a"]
            return self._send_json(200, {
                "hand": rows,
                "as_of": as_of,
                "editable": bool(first and first["status"] == "open"),
                "denominations": E.denominations(conn),
            })

        if method == "PUT" and path == "/api/opening":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.update_opening(conn, user, d.get("hand")))

        # ---------------- اللوحة والأشهر ----------------
        if method == "GET" and path == "/api/dashboard":
            self._require_auth(conn)
            return self._send_json(200, R.dashboard(conn))

        if method == "GET" and path == "/api/months":
            self._require_auth(conn)
            return self._send_json(200, {"months": R.months_table(conn)})

        if method == "POST" and path == "/api/months/open-next":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.open_next_month(conn, user, d.get("year"), d.get("month")))

        if m := _match(path, r"/api/months/(\d+)/sheet"):
            self._require_auth(conn)
            sh = E.month_sheet(conn, int(m[0]))
            if not sh:
                raise not_found("الشهر غير موجود")
            sh["label"] = R.month_label(sh["month"])
            return self._send_json(200, sh)

        if m := _match(path, r"/api/months/(\d+)/prices"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.set_prices(conn, user, int(m[0]), d.get("prices"), confirm=bool(d.get("confirm"))))

        if m := _match(path, r"/api/months/(\d+)/counts"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.set_counts(conn, user, int(m[0]), d.get("counts")))

        if m := _match(path, r"/api/months/(\d+)/finance"):
            user = self._require_admin(conn)
            d = self._read_json()
            mid = int(m[0])
            if "cutoff_date" in d and d["cutoff_date"] is not None:
                S.set_cutoff_date(conn, user, mid, d["cutoff_date"])
            return self._send_json(200, S.set_finance(conn, user, mid, d))

        if m := _match(path, r"/api/months/(\d+)/close"):
            user = self._require_admin(conn)
            d = self._read_json()
            mid = int(m[0])
            res = S.close_month(conn, user, mid, d.get("note"))
            mo = E.month_row(conn, mid)
            csv_data = R.export_month_sheet(conn, mid)
            if csv_data and mo:
                res["export_file"] = backup.save_month_close_csv(csv_data, self.app.backup_dir, mo["year"], mo["month"])
            return self._send_json(200, res)

        if m := _match(path, r"/api/months/(\d+)/reopen"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.reopen_month(conn, user, int(m[0]), d.get("reason")))

        if m := _match(path, r"/api/months/(\d+)/activity"):
            self._require_auth(conn)
            mid = int(m[0])
            if not E.month_row(conn, mid):
                raise not_found("الشهر غير موجود")
            return self._send_json(200, R.month_activity(conn, mid))

        if m := _match(path, r"/api/months/(\d+)/report"):
            self._require_auth(conn)
            rep = R.month_report(conn, int(m[0]))
            if not rep:
                raise not_found("الشهر غير موجود")
            return self._send_json(200, rep)

        # ---------------- المطبوعات والتسويات ----------------
        if method == "POST" and path == "/api/prints":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.add_print(conn, user, d.get("date"), d.get("denomination_id"), d.get("qty"), d.get("label", "")))

        if m := _match(path, r"/api/prints/(\d+)/void"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.void_print(conn, user, int(m[0]), d.get("reason")))

        if method == "POST" and path == "/api/adjustments":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.add_adjustment(conn, user, d.get("date"), d.get("denomination_id"), d.get("qty"), d.get("reason"), d.get("note", "")))

        if m := _match(path, r"/api/adjustments/(\d+)/void"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.void_adjustment(conn, user, int(m[0]), d.get("reason")))

        # ---------------- البقايل ----------------
        if method == "GET" and path == "/api/retailers":
            self._require_auth(conn)
            upto = self._q_int(qs, "month_id")
            today = None
            if upto is not None:
                mo = E.month_row(conn, upto)
                if not mo:
                    raise not_found("الشهر غير موجود")
                if mo["status"] == "closed":
                    today = datetime.date.fromisoformat(mo["cutoff_date"])
            inc_inact = qs.get("include_inactive", ["1"])[0] != "0"
            rows = E.retailers_overview(conn, upto_month_id=upto, today=today, include_inactive=inc_inact)
            denoms = E.denominations(conn)
            totals = {d["id"]: sum(r["stock"].get(d["id"], 0) for r in rows) for d in denoms}
            return self._send_json(200, {
                "retailers": rows,
                "denominations": denoms,
                "totals": totals,
                "total_cards": sum(r["total_cards"] for r in rows),
                "total_debt": sum(r["debt"] for r in rows),
            })

        if method == "POST" and path == "/api/retailers":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.create_retailer(conn, user, d.get("name"), d.get("phone", ""), d.get("note", ""), d.get("quota")))

        if m := _match(path, r"/api/retailers/(\d+)"):
            rid = int(m[0])
            if method == "GET":
                self._require_auth(conn)
                det = R.retailer_detail(conn, rid)
                if not det:
                    raise not_found("بقالة غير موجودة")
                om = E.open_month(conn)
                det["prices"] = {k: v[0] for k, v in E.prices_by_denom(conn, om["id"]).items()} if om else {}
                det["denominations"] = E.denominations(conn)
                det["can_opening_cards"] = bool(om and E.prev_month_of(conn, om) is None)
                return self._send_json(200, det)
            if method == "PUT":
                user = self._require_admin(conn)
                return self._send_json(200, S.update_retailer(conn, user, rid, self._read_json()))

        if m := _match(path, r"/api/retailers/(\d+)/deliver"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.deliver(conn, user, int(m[0]), d.get("date"), d.get("items"), d.get("note", "")))

        if m := _match(path, r"/api/retailers/(\d+)/settle"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.settle(conn, user, int(m[0]), d.get("date"), d.get("items"), d.get("paid"), d.get("deliver_items"), d.get("note", "")))

        if m := _match(path, r"/api/retailers/(\d+)/return"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.return_cards(conn, user, int(m[0]), d.get("date"), d.get("items"), d.get("note", "")))

        if m := _match(path, r"/api/retailers/(\d+)/payment"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.add_payment(conn, user, int(m[0]), d.get("date"), d.get("amount"), d.get("note", "")))

        if m := _match(path, r"/api/retailers/(\d+)/opening"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.add_opening(conn, user, int(m[0]), d.get("date"), d.get("items"), d.get("debt"), d.get("note", "")))

        if method == "POST" and path == "/api/direct-sale":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.direct_sale(conn, user, d.get("date"), d.get("items"), d.get("paid"), d.get("note", "")))

        if m := _match(path, r"/api/moves/(\d+)/void"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.void_move(conn, user, int(m[0]), d.get("reason")))

        # ---------------- المصروفات ----------------
        if method == "GET" and path == "/api/expenses":
            self._require_auth(conn)
            return self._send_json(200, R.expenses_report(conn, self._q_int(qs, "year"), self._q_int(qs, "month")))

        if method == "POST" and path == "/api/expenses":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.add_expense(
                conn, user, d.get("paid_date"), d.get("category_id"), d.get("description"),
                d.get("amount"), d.get("payee", ""), d.get("note", ""), d.get("due_year"), d.get("due_month"),
            ))

        if m := _match(path, r"/api/expenses/(\d+)"):
            if method == "PUT":
                user = self._require_admin(conn)
                return self._send_json(200, S.update_expense(conn, user, int(m[0]), self._read_json()))

        if m := _match(path, r"/api/expenses/(\d+)/void"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.void_expense(conn, user, int(m[0]), d.get("reason")))

        if method == "GET" and path == "/api/expense-categories":
            self._require_auth(conn)
            return self._send_json(200, {"categories": [dict(r) for r in conn.execute("SELECT * FROM expense_categories ORDER BY id")]})

        if method == "POST" and path == "/api/expense-categories":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.save_category(conn, user, None, d.get("name")))

        if m := _match(path, r"/api/expense-categories/(\d+)"):
            if method == "PUT":
                user = self._require_admin(conn)
                d = self._read_json()
                return self._send_json(200, S.save_category(conn, user, int(m[0]), d.get("name"), d.get("active", True)))

        # ---------------- الديون والشركاء ----------------
        if method == "GET" and path == "/api/debts":
            self._require_auth(conn)
            return self._send_json(200, {"debts": R.debts_summary(conn)})

        if method == "POST" and path == "/api/debts":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.add_debt(conn, user, d.get("creditor"), d.get("amount"), d.get("opened_date"), d.get("note", "")))

        if m := _match(path, r"/api/debts/(\d+)/pay"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.pay_debt(conn, user, int(m[0]), d.get("date"), d.get("amount"), d.get("note", "")))

        if m := _match(path, r"/api/debts/(\d+)/status"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.set_debt_status(conn, user, int(m[0]), d.get("status"), d.get("reason")))

        if m := _match(path, r"/api/debt-payments/(\d+)/void"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.void_debt_payment(conn, user, int(m[0]), d.get("reason")))

        if method == "GET" and path == "/api/partners":
            self._require_auth(conn)
            return self._send_json(200, {"partners": R.partners_summary(conn)})

        if method == "POST" and path == "/api/partners":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.save_partner(conn, user, None, d.get("name")))

        if m := _match(path, r"/api/partners/(\d+)"):
            if method == "PUT":
                user = self._require_admin(conn)
                d = self._read_json()
                return self._send_json(200, S.save_partner(conn, user, int(m[0]), d.get("name"), d.get("active", True)))

        if m := _match(path, r"/api/partners/(\d+)/entries"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.add_partner_entry(conn, user, int(m[0]), d.get("date"), d.get("type"), d.get("amount"), d.get("note", "")))

        if m := _match(path, r"/api/partner-entries/(\d+)/void"):
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(200, S.void_partner_entry(conn, user, int(m[0]), d.get("reason")))

        # ---------------- التقارير والتصدير ----------------
        if method == "GET" and path == "/api/reports/denominations":
            self._require_auth(conn)
            return self._send_json(200, R.denomination_analysis(conn))

        if method == "GET" and path == "/api/reports/retailer-aging":
            self._require_auth(conn)
            return self._send_json(200, {"rows": R.retailer_aging(conn)})

        if method == "GET" and path.startswith("/api/export/"):
            self._require_auth(conn)
            data, fname = None, None
            if path == "/api/export/months.csv":
                data, fname = R.export_months(conn), "saba_months.csv"
            elif m := _match(path, r"/api/export/month/(\d+)\.csv"):
                data = R.export_month_sheet(conn, int(m[0]))
                if data is None:
                    raise not_found("الشهر غير موجود")
                fname = f"saba_month_{m[0]}.csv"
            elif path == "/api/export/expenses.csv":
                data, fname = R.export_expenses(conn, self._q_int(qs, "year"), self._q_int(qs, "month")), "saba_expenses.csv"
            elif path == "/api/export/retailers.csv":
                data, fname = R.export_retailers(conn), "saba_retailers.csv"
            elif path == "/api/export/denominations.csv":
                data, fname = R.export_denominations(conn), "saba_denominations.csv"
            elif path == "/api/export/debts.csv":
                data, fname = R.export_debts(conn), "saba_debts.csv"
            if data is not None:
                return self._send_bytes(
                    200,
                    data,
                    "text/csv; charset=utf-8",
                    extra_headers=[("Content-Disposition", f'attachment; filename="{fname}"')],
                    is_api=True,
                )

        # ---------------- الإعدادات والفئات والمستخدمون والسجل والنسخ ----------------
        if method == "GET" and path == "/api/denominations":
            self._require_auth(conn)
            return self._send_json(200, {"denominations": E.denominations(conn)})

        if method == "POST" and path == "/api/denominations":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.save_denomination(conn, user, None, d.get("value"), d.get("label")))

        if m := _match(path, r"/api/denominations/(\d+)"):
            if method == "PUT":
                user = self._require_admin(conn)
                d = self._read_json()
                return self._send_json(200, S.save_denomination(conn, user, int(m[0]), label=d.get("label"), active=d.get("active"), sort=d.get("sort")))

        if method == "PUT" and path == "/api/settings":
            user = self._require_admin(conn)
            return self._send_json(200, S.update_settings(conn, user, self._read_json()))

        if method == "GET" and path == "/api/users":
            self._require_admin(conn)
            rows = [dict(r) for r in conn.execute(
                "SELECT id, username, name, role, must_change, active, created_at FROM users ORDER BY id"
            )]
            return self._send_json(200, {"users": rows})

        if method == "POST" and path == "/api/users":
            user = self._require_admin(conn)
            d = self._read_json()
            return self._send_json(201, S.create_user(conn, user, d.get("username"), d.get("name"), d.get("role"), d.get("password")))

        if m := _match(path, r"/api/users/(\d+)"):
            if method == "PUT":
                user = self._require_admin(conn)
                return self._send_json(200, S.update_user(conn, user, int(m[0]), self._read_json()))

        if method == "GET" and path == "/api/audit":
            self._require_auth(conn)
            limit = min(max(self._q_int(qs, "limit", 200), 1), 500)
            offset = max(self._q_int(qs, "offset", 0), 0)
            entity = (qs.get("entity", [None])[0] or None)
            return self._send_json(200, {"entries": R.audit_log_list(conn, limit, offset, entity)})

        if method == "GET" and path == "/api/backups":
            self._require_admin(conn)
            return self._send_json(200, {"backups": backup.list_backups(self.app.backup_dir)})

        if method == "POST" and path == "/api/backups":
            user = self._require_admin(conn)
            keep = int(db.get_setting(conn, "backup_keep_days", "30"))
            info = backup.create_backup(self.app.db_path, self.app.backup_dir, tag="manual", keep_days=keep)
            with db.tx(conn):
                S.audit(conn, user, "backup", None, "create", after={"filename": info["filename"], "size": info["size"]})
            return self._send_json(201, info)

        if method == "GET" and path == "/api/backups/download":
            self._require_admin(conn)
            fname = qs.get("file", [None])[0]
            if fname:
                p = backup.safe_backup_path(self.app.backup_dir, fname)
                data = p.read_bytes()
                dl_name = p.name
            else:
                data = backup.snapshot_bytes(self.app.db_path)
                dl_name = f"saba_backup_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
            return self._send_bytes(
                200,
                data,
                "application/octet-stream",
                extra_headers=[("Content-Disposition", f'attachment; filename="{dl_name}"')],
                is_api=True,
            )

        raise not_found("نقطة النهاية غير موجودة")


class SabaHTTPServer(http.server.ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, addr, app, quiet=False):
        self.app = app
        self.quiet = quiet
        super().__init__(addr, SabaHandler)


def ensure_daily_backup(app):
    today_prefix = f"saba_daily_{datetime.datetime.now().strftime('%Y%m%d')}_"
    if app.backup_dir.exists() and any(p.name.startswith(today_prefix) for p in app.backup_dir.glob("*.db")):
        return None
    if not app.db_path.exists():
        return None
    conn = app.conn()
    try:
        keep = int(db.get_setting(conn, "backup_keep_days", "30"))
    finally:
        conn.close()
    return backup.create_backup(app.db_path, app.backup_dir, tag="daily", keep_days=keep)


def start_backup_scheduler(app, stop_event, interval_seconds=3600):
    def _loop():
        while not stop_event.is_set():
            try:
                app.rwlock.acquire_read()
                try:
                    ensure_daily_backup(app)
                finally:
                    app.rwlock.release_read()
            except Exception:
                pass
            stop_event.wait(interval_seconds)

    t = threading.Thread(target=_loop, name="saba-daily-backup", daemon=True)
    t.start()
    return t


def create_server(db_path, host="127.0.0.1", port=8000, backup_dir=None, static_dir=None,
                  defaults_path=None, admin_password=None, quiet=False, enable_scheduler=True):
    db_path = pathlib.Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    app = SabaApp(db_path, backup_dir=backup_dir, static_dir=static_dir, defaults_path=defaults_path)
    conn = app.conn()
    try:
        generated_pw = db.init_db(conn, app.load_defaults(), admin_password=admin_password)
    finally:
        conn.close()

    srv = SabaHTTPServer((host, port), app, quiet=quiet)
    srv.generated_password = generated_pw
    srv.stop_event = threading.Event()
    if enable_scheduler:
        start_backup_scheduler(app, srv.stop_event)
    return srv
