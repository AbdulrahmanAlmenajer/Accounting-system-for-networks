"""اختبارات الخادم الحي والمصادقة والصلاحيات والأمان والنسخ الاحتياطي والاستعادة."""
import http.cookiejar
import json
import pathlib
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from helpers import ROOT  # noqa: F401
from saba import server


class HttpClient:
    def __init__(self, base_url):
        self.base_url = base_url
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def request(self, method, path, body=None, headers=None, raw_bytes=None, add_csrf=True):
        url = self.base_url + path
        hdrs = dict(headers or {})
        data = None
        if raw_bytes is not None:
            data = raw_bytes
            if add_csrf:
                hdrs.setdefault("X-Requested-With", "XMLHttpRequest")
        elif body is not None:
            data = json.dumps(body).encode("utf-8")
            if add_csrf:
                hdrs.setdefault("Content-Type", "application/json")
        elif method in ("POST", "PUT", "DELETE") and add_csrf:
            hdrs.setdefault("X-Requested-With", "XMLHttpRequest")
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with self.opener.open(req, timeout=10) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as err:
            try:
                return err.code, dict(err.headers), err.read()
            finally:
                err.close()

    def json(self, method, path, body=None, headers=None):
        st, hdrs, raw = self.request(method, path, body=body, headers=headers)
        return st, hdrs, json.loads(raw.decode("utf-8"))


class LiveServerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_path = pathlib.Path(self._tmp.name)
        self.db_path = self.tmp_path / "live.db"
        self.backup_dir = self.tmp_path / "backups"
        self.srv = server.create_server(
            self.db_path, host="127.0.0.1", port=0, backup_dir=self.backup_dir,
            admin_password=None, quiet=True, enable_scheduler=False,
        )
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.stop_event.set()
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=5)
        self._tmp.cleanup()

    def test_auth_must_change_rbac_throttle_cycle_and_backup_restore(self):
        c = HttpClient(self.base)

        # 1. غير المسجل لا يقرأ API المحمية
        st, hdrs, data = c.json("GET", "/api/dashboard")
        self.assertEqual(st, 401)
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(hdrs.get("X-Frame-Options"), "DENY")
        self.assertEqual(hdrs.get("Cache-Control"), "no-store")

        # 2. تقييد محاولات الدخول الفاشلة (5 مرات -> 429)
        for _ in range(5):
            st, _, _ = c.json("POST", "/api/login", {"username": "admin", "password": "wrong-password"})
            self.assertEqual(st, 401)
        st, _, d_lock = c.json("POST", "/api/login", {"username": "admin", "password": self.srv.generated_password})
        self.assertEqual(st, 429)
        self.assertEqual(d_lock["code"], "throttled")

        # مسح عداد الفشل عبر دخول من مستخدم آخر بعد إعادة إنشاء الخادم بكلمة معروفة؟
        # بدلاً من الانتظار 5 دقائق نعيد تعيين throttle في الاختبار لمحاكاة انتهاء الحظر
        self.srv.app.throttle._fails.clear()

        # 3. دخول بكلمة المرور المولَّدة -> يجب تغييرها أولاً
        st, _, login_res = c.json("POST", "/api/login", {"username": "admin", "password": self.srv.generated_password})
        self.assertEqual(st, 200)
        self.assertTrue(login_res["user"]["must_change"])
        st, _, must_res = c.json("GET", "/api/bootstrap")
        self.assertEqual(st, 403)
        self.assertEqual(must_res["code"], "must_change_password")

        st, _, _ = c.json("POST", "/api/me/password", {
            "old_password": self.srv.generated_password,
            "new_password": "StrongAdminPassword1",
        })
        self.assertEqual(st, 200)

        # 4. فحص CSRF على طلب كتابة بدون ترويسة JSON أو X-Requested-With
        st_csrf, _, _ = c.request("PUT", "/api/settings", raw_bytes=b"{}", headers={"Content-Type": "text/plain"}, add_csrf=False)
        self.assertEqual(st_csrf, 403)

        # 5. إنشاء مستخدم مشاهد (viewer) والتحقق أنه لا يكتب
        st, _, _ = c.json("POST", "/api/users", {
            "username": "partner1", "name": "الشريك 1", "role": "viewer", "password": "ViewerPass123",
        })
        self.assertEqual(st, 201)

        # 6. دورة شهر كاملة عبر HTTP
        st, _, boot = c.json("GET", "/api/bootstrap")
        self.assertEqual(st, 200)
        denoms = {d["value_yer"]: d["id"] for d in boot["denominations"]}
        st, _, setup_res = c.json("POST", "/api/setup", {
            "year": 2026, "month": 12, "as_of": "2026-12-01",
            "hand": {str(denoms[100]): 500}, "prices": {str(denoms[100]): 85},
        })
        self.assertEqual(st, 201)
        mid = setup_res["month_id"]

        st, _, r_res = c.json("POST", "/api/retailers", {"name": "بقالة السعيد"})
        self.assertEqual(st, 201)
        rid = r_res["id"]

        st, _, _ = c.json("POST", "/api/prints", {"date": "2026-12-02", "denomination_id": denoms[100], "qty": 200})
        self.assertEqual(st, 201)
        st, _, _ = c.json("POST", f"/api/retailers/{rid}/deliver", {
            "date": "2026-12-03", "items": [{"denomination_id": denoms[100], "qty": 300}],
        })
        self.assertEqual(st, 201)
        st, _, _ = c.json("POST", f"/api/retailers/{rid}/settle", {
            "date": "2026-12-10", "items": [{"denomination_id": denoms[100], "qty": 120}],
        })
        self.assertEqual(st, 201)
        st, _, _ = c.json("PUT", f"/api/months/{mid}/counts", {"counts": {str(denoms[100]): 400}})
        self.assertEqual(st, 200)
        st, _, close_res = c.json("POST", f"/api/months/{mid}/close", {})
        self.assertEqual(st, 200)
        self.assertEqual(close_res["income"]["sales"], 120 * 85)
        # تأكد من حفظ نسخة CSV تلقائياً عند الإقفال
        self.assertTrue(pathlib.Path(close_res["export_file"]).is_file())

        # 7. فحص تصدير CSV
        st, hdrs, csv_raw = c.request("GET", f"/api/export/month/{mid}.csv")
        self.assertEqual(st, 200)
        self.assertIn("text/csv", hdrs.get("Content-Type", ""))
        self.assertTrue(csv_raw.startswith(b"\xef\xbb\xbf"))

        # 8. النسخ الاحتياطي والاستعادة
        st, _, snap_bytes = c.request("GET", "/api/backups/download")
        self.assertEqual(st, 200)
        self.assertTrue(snap_bytes.startswith(b"SQLite format 3\x00"))

        # افتح الشهر التالي ثم أضف بقالة إضافية بعد أخذ اللقطة
        st, _, _ = c.json("POST", "/api/months/open-next", {})
        self.assertEqual(st, 201)
        st, _, _ = c.json("POST", "/api/retailers", {"name": "بقالة بعد النسخة"})
        self.assertEqual(st, 201)

        # رفع ملف تالف للاستعادة يُرفض
        st, _, _ = c.json("POST", "/api/backups/restore", body=None)
        st_bad, _, _ = c.request("POST", "/api/backups/restore", raw_bytes=b"not a db",
                                 headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(st_bad, 400)

        # استعادة اللقطة السابقة
        st, _, rest = c.request("POST", "/api/backups/restore", raw_bytes=snap_bytes,
                                headers={"Content-Type": "application/octet-stream"})
        self.assertEqual(st, 200)
        st, _, rets = c.json("GET", "/api/retailers")
        names = [r["name"] for r in rets["retailers"]]
        self.assertIn("بقالة السعيد", names)
        self.assertNotIn("بقالة بعد النسخة", names)

        # 9. جلسة المشاهد: يقرأ فقط ولا يكتب ولا يحمّل النسخ الاحتياطية
        v = HttpClient(self.base)
        st, _, _ = v.json("POST", "/api/login", {"username": "partner1", "password": "ViewerPass123"})
        self.assertEqual(st, 200)
        st, _, _ = v.json("POST", "/api/me/password", {"old_password": "ViewerPass123", "new_password": "ViewerPass1234"})
        self.assertEqual(st, 200)
        st, _, _ = v.json("GET", "/api/dashboard")
        self.assertEqual(st, 200)
        st, _, _ = v.json("GET", "/api/audit")
        self.assertEqual(st, 200)
        st, _, _ = v.json("POST", "/api/retailers", {"name": "ممنوع"})
        self.assertEqual(st, 403)
        st, _, _ = v.json("GET", "/api/backups")
        self.assertEqual(st, 403)
        st, _, _ = v.json("GET", "/api/users")
        self.assertEqual(st, 403)

    def test_full_api_routes_sqli_and_cli(self):
        import subprocess
        import sys
        # إعادة تعيين الخادم بكلمة مرور محددة لاختبار جميع المسارات بسرعة
        self.srv.stop_event.set()
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(timeout=5)

        db2 = self.tmp_path / "full.db"
        bk2 = self.tmp_path / "bk2"
        self.srv = server.create_server(
            db2, host="127.0.0.1", port=0, backup_dir=bk2,
            admin_password="AdminPass123!", quiet=True, enable_scheduler=False,
        )
        self.port = self.srv.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

        c = HttpClient(self.base)
        st, _, _ = c.json("POST", "/api/login", {"username": "admin", "password": "AdminPass123!"})
        self.assertEqual(st, 200)
        st, _, boot = c.json("GET", "/api/bootstrap")
        denoms = {d["value_yer"]: d["id"] for d in boot["denominations"]}
        cat_id = boot["expense_categories"][0]["id"]

        st, _, su = c.json("POST", "/api/setup", {
            "year": 2026, "month": 12, "as_of": "2026-12-01",
            "hand": {str(denoms[100]): 1000}, "prices": {str(denoms[100]): 85},
        })
        mid = su["month_id"]

        # تحديث الافتتاحي وتاريخ القطع
        st, _, _ = c.json("PUT", "/api/opening", {"hand": {str(denoms[100]): 1100}})
        self.assertEqual(st, 200)
        st, _, _ = c.json("PUT", f"/api/months/{mid}/finance", {"mgmt_salary": 5000, "other_revenue": 1000, "cutoff_date": "2026-12-30"})
        self.assertEqual(st, 200)

        # بقالة + افتتاحي + تسليم + محاسبة + ترجيع + دفعة + بيع مباشر
        rid = c.json("POST", "/api/retailers", {"name": "بقالة ' OR 1=1 --", "phone": "777"})[2]["id"]
        self.assertEqual(c.json("POST", f"/api/retailers/{rid}/opening", {
            "date": "2026-12-01", "items": [{"denomination_id": denoms[100], "qty": 50}], "debt": 2000,
        })[0], 201)
        self.assertEqual(c.json("POST", f"/api/retailers/{rid}/deliver", {
            "date": "2026-12-02", "items": [{"denomination_id": denoms[100], "qty": 100}],
        })[0], 201)
        self.assertEqual(c.json("POST", f"/api/retailers/{rid}/settle", {
            "date": "2026-12-05", "items": [{"denomination_id": denoms[100], "qty": 60}], "paid": 3000,
        })[0], 201)
        self.assertEqual(c.json("POST", f"/api/retailers/{rid}/return", {
            "date": "2026-12-06", "items": [{"denomination_id": denoms[100], "qty": 10}],
        })[0], 201)
        self.assertEqual(c.json("POST", f"/api/retailers/{rid}/payment", {
            "date": "2026-12-07", "amount": 1000,
        })[0], 201)
        self.assertEqual(c.json("POST", "/api/direct-sale", {
            "date": "2026-12-08", "items": [{"denomination_id": denoms[100], "qty": 20}],
        })[0], 201)
        st, _, det = c.json("GET", f"/api/retailers/{rid}")
        self.assertEqual(st, 200)
        self.assertEqual(det["retailer"]["stock"][str(denoms[100])], 80)

        # مطبوعات وتسويات ومصروفات وإلغاء
        self.assertEqual(c.json("POST", "/api/prints", {"date": "2026-12-03", "denomination_id": denoms[100], "qty": 200, "label": "b1"})[0], 201)
        aid = c.json("POST", "/api/adjustments", {"date": "2026-12-04", "denomination_id": denoms[100], "qty": 5, "reason": "damaged"})[2]["id"]
        self.assertEqual(c.json("POST", f"/api/adjustments/{aid}/void", {"reason": "تصحيح"})[0], 200)
        eid = c.json("POST", "/api/expenses", {"paid_date": "2026-12-09", "category_id": cat_id, "description": "كهرباء", "amount": 15000})[2]["id"]
        self.assertEqual(c.json("PUT", f"/api/expenses/{eid}", {"amount": 16000})[0], 200)

        # الديون والشركاء
        did = c.json("POST", "/api/debts", {"creditor": "دائن", "amount": 10000, "opened_date": "2025-01-01"})[2]["id"]
        self.assertEqual(c.json("POST", f"/api/debts/{did}/pay", {"date": "2026-12-10", "amount": 2500})[0], 201)
        p_id = boot["partners"][0]["id"]
        self.assertEqual(c.json("POST", f"/api/partners/{p_id}/entries", {"date": "2026-12-11", "type": "cash_in", "amount": 5000})[0], 201)

        # الجرد والإقفال والتقارير
        # متوقع عندي = 1100 + 200 - 100 + 10 - 20 = 1190
        self.assertEqual(c.json("PUT", f"/api/months/{mid}/counts", {"counts": {str(denoms[100]): 1190}})[0], 200)
        st, _, cl = c.json("POST", f"/api/months/{mid}/close", {})
        self.assertEqual(st, 200)
        self.assertEqual(cl["income"]["debt_payment"], 2500)

        for ep in ("/api/dashboard", "/api/months", f"/api/months/{mid}/sheet", f"/api/months/{mid}/activity",
                   f"/api/months/{mid}/report", f"/api/retailers?month_id={mid}", "/api/expenses",
                   "/api/debts", "/api/partners", "/api/reports/denominations", "/api/reports/retailer-aging",
                   "/api/audit", "/api/backups"):
            st_g, _, _ = c.json("GET", ep)
            self.assertEqual(st_g, 200, f"فشل GET {ep}")

        for csv_ep in ("/api/export/months.csv", "/api/export/expenses.csv", "/api/export/retailers.csv",
                       "/api/export/denominations.csv", "/api/export/debts.csv"):
            st_c, _, _ = c.request("GET", csv_ep)
            self.assertEqual(st_c, 200, f"فشل {csv_ep}")

        # فحص حقن SQL في معامل الاستعلام (مُرمّز URL)
        import urllib.parse
        st_sqli, _, sqli_data = c.json("GET", "/api/audit?entity=" + urllib.parse.quote("x' OR '1'='1"))
        self.assertEqual(st_sqli, 200)
        self.assertEqual(sqli_data["entries"], [])

        # CLI: backup / restore / reset-password
        r_bk = subprocess.run([sys.executable, str(ROOT / "run.py"), "--db", str(db2), "--backup-dir", str(bk2), "backup"],
                              capture_output=True, text=True, check=True)
        self.assertIn("saba_manual_", r_bk.stdout)
        bk_file = sorted(bk2.glob("saba_manual_*.db"))[0]
        subprocess.run([sys.executable, str(ROOT / "run.py"), "--db", str(db2), "--backup-dir", str(bk2), "restore", str(bk_file)],
                       capture_output=True, text=True, check=True)
        subprocess.run([sys.executable, str(ROOT / "run.py"), "--db", str(db2), "reset-password", "admin", "CliNewPass123"],
                       capture_output=True, text=True, check=True)
        c2 = HttpClient(self.base)
        self.assertEqual(c2.json("POST", "/api/login", {"username": "admin", "password": "CliNewPass123"})[0], 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
