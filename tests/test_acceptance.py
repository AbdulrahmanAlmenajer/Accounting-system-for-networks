"""اختبارات القبول (القسم 13) والضوابط (القسم 7) ومنع أخطاء النظام القديم (القسم 3)."""
import datetime
import unittest

from helpers import ADMIN, DbCase, E, R, S
from saba.errors import ApiError


class AcceptanceTests(DbCase):
    def _setup_example_4_7(self):
        hand = {self.d(100): 1900, self.d(200): 400, self.d(250): 500}
        prices = {self.d(100): 85, self.d(200): 180, self.d(250): 220}
        mid = S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01", hand, prices)["month_id"]
        r1 = S.create_retailer(self.conn, ADMIN, "بقالة النور")["id"]
        r2 = S.create_retailer(self.conn, ADMIN, "بقالة الأمل")["id"]
        S.add_opening(self.conn, ADMIN, r1, "2026-12-01", [
            {"denomination_id": self.d(100), "qty": 500},
            {"denomination_id": self.d(200), "qty": 200},
            {"denomination_id": self.d(250), "qty": 300},
        ])
        S.add_opening(self.conn, ADMIN, r2, "2026-12-01", [
            {"denomination_id": self.d(100), "qty": 487},
            {"denomination_id": self.d(200), "qty": 111},
            {"denomination_id": self.d(250), "qty": 189},
        ])
        S.add_print(self.conn, ADMIN, "2026-12-03", self.d(100), 4000, "b100-1")
        S.add_print(self.conn, ADMIN, "2026-12-03", self.d(200), 1000, "b200-1")
        S.deliver(self.conn, ADMIN, r1, "2026-12-05", [
            {"denomination_id": self.d(100), "qty": 1500},
            {"denomination_id": self.d(200), "qty": 500},
            {"denomination_id": self.d(250), "qty": 200},
        ])
        S.deliver(self.conn, ADMIN, r2, "2026-12-05", [
            {"denomination_id": self.d(100), "qty": 1000},
            {"denomination_id": self.d(200), "qty": 300},
            {"denomination_id": self.d(250), "qty": 100},
        ])
        S.settle(self.conn, ADMIN, r1, "2026-12-20", [
            {"denomination_id": self.d(100), "qty": 1587},
            {"denomination_id": self.d(200), "qty": 600},
            {"denomination_id": self.d(250), "qty": 250},
        ])
        S.settle(self.conn, ADMIN, r2, "2026-12-22", [
            {"denomination_id": self.d(100), "qty": 1000},
            {"denomination_id": self.d(200), "qty": 400},
            {"denomination_id": self.d(250), "qty": 150},
        ])
        cat = self.conn.execute("SELECT id FROM expense_categories LIMIT 1").fetchone()["id"]
        S.add_expense(self.conn, ADMIN, "2026-12-15", cat, "مصروفات تشغيل وتوسعة", 300000)
        S.set_finance(self.conn, ADMIN, mid, {"mgmt_salary": 30000})
        S.set_counts(self.conn, ADMIN, mid, {self.d(100): 3400, self.d(200): 600, self.d(250): 200})
        return mid, r1, r2

    # 1. مثال 4.7 بالكامل
    def test_01_section_4_7_example(self):
        mid, _, _ = self._setup_example_4_7()
        sh = E.month_sheet(self.conn, mid)
        by_v = {ln["value"]: ln for ln in sh["lines"]}
        self.assertEqual((by_v[100]["A"], by_v[100]["B"], by_v[100]["D"], by_v[100]["E"],
                          by_v[100]["F"], by_v[100]["H"], by_v[100]["M"], by_v[100]["variance"]),
                         (2887, 4000, 6887, 3400, 900, 2587, 219895, 0))
        self.assertEqual((by_v[200]["A"], by_v[200]["B"], by_v[200]["D"], by_v[200]["E"],
                          by_v[200]["F"], by_v[200]["H"], by_v[200]["M"], by_v[200]["variance"]),
                         (711, 1000, 1711, 600, 111, 1000, 180000, 0))
        self.assertEqual((by_v[250]["A"], by_v[250]["B"], by_v[250]["D"], by_v[250]["E"],
                          by_v[250]["F"], by_v[250]["H"], by_v[250]["M"], by_v[250]["variance"]),
                         (989, 0, 989, 200, 389, 400, 88000, 0))
        self.assertEqual((sh["totals"]["B"], sh["totals"]["D"], sh["totals"]["E"],
                          sh["totals"]["F"], sh["totals"]["H"], sh["totals"]["M"]),
                         (5000, 9587, 4200, 1400, 3987, 487895))
        inc = sh["income"]
        self.assertEqual((inc["sales"], inc["expenses_total"], inc["profit_before_salary"],
                          inc["mgmt_salary"], inc["distributable"], inc["share_each"], inc["carry_out"]),
                         (487895, 300000, 187895, 30000, 157895, 52631, 2))
        self.assertEqual(sh["blockers"], [])
        self.assertFalse(sh["needs_note"])

    # 2. اختبار الفرق (أبو250 بـ 190 بدل 200)
    def test_02_variance_detection_v5(self):
        mid, _, _ = self._setup_example_4_7()
        S.set_counts(self.conn, ADMIN, mid, {self.d(250): 190})
        sh = E.month_sheet(self.conn, mid)
        ln250 = next(x for x in sh["lines"] if x["value"] == 250)
        self.assertEqual((ln250["G"], ln250["H"], ln250["variance"], ln250["unexplained_value"]),
                         (579, 410, 10, 2200))
        v5 = [a for a in sh["alerts"] if a["code"] == "V5"]
        self.assertTrue(v5 and v5[0]["level"] == "red")
        self.assertIn("10", v5[0]["message"])
        self.assertIn("2,200", v5[0]["message"])
        with self.assertRaises(ApiError) as ctx:
            S.close_month(self.conn, ADMIN, mid)
        self.assertEqual(ctx.exception.code, "note_required")
        S.close_month(self.conn, ADMIN, mid, "10 كروت مفقودة أثناء النقل")
        rep = R.month_report(self.conn, mid)
        self.assertTrue(any(a["code"] == "V5" for a in rep["sheet"]["alerts"]))

    # 3. محاولة إقفال بمباع سالب تُرفض مع إظهار الفئة والفرق (V1)
    def test_03_negative_sold_blocked_v1(self):
        mid, _, _ = self._setup_example_4_7()
        S.set_counts(self.conn, ADMIN, mid, {self.d(250): 800})
        sh = E.month_sheet(self.conn, mid)
        v1 = [a for a in sh["blockers"] if a["code"] == "V1"]
        self.assertTrue(v1)
        self.assertIn("أبو250", v1[0]["message"])
        with self.assertRaises(ApiError) as ctx:
            S.close_month(self.conn, ADMIN, mid, "تجربة")
        self.assertEqual(ctx.exception.code, "close_blocked")

    # 4. محاسبة بقالة على أكثر مما عندها تُرفض (V4)
    def test_04_settle_exceeds_retailer_stock_v4(self):
        S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01", {self.d(100): 500}, {self.d(100): 85})
        rid = S.create_retailer(self.conn, ADMIN, "بقالة")["id"]
        S.deliver(self.conn, ADMIN, rid, "2026-12-02", [{"denomination_id": self.d(100), "qty": 20}])
        with self.assertRaises(ApiError) as ctx:
            S.settle(self.conn, ADMIN, rid, "2026-12-03", [{"denomination_id": self.d(100), "qty": 25}])
        self.assertEqual(ctx.exception.code, "exceeds_stock")
        with self.assertRaises(ApiError) as ctx2:
            S.return_cards(self.conn, ADMIN, rid, "2026-12-03", [{"denomination_id": self.d(100), "qty": 21}])
        self.assertEqual(ctx2.exception.code, "exceeds_stock")

    # 5. أول الشهر لا يُعدَّل + رفض تصحيح حركة في شهر مقفل (V2 + V10)
    def test_05_locked_opening_and_closed_month_v2_v10(self):
        mid, r1, _ = self._setup_example_4_7()
        S.close_month(self.conn, ADMIN, mid)
        with self.assertRaises(ApiError) as ctx:
            S.update_opening(self.conn, ADMIN, {self.d(100): 9999})
        self.assertEqual(ctx.exception.code, "month_closed")
        with self.assertRaises(ApiError) as ctx2:
            S.set_prices(self.conn, ADMIN, mid, {self.d(100): 90})
        self.assertEqual(ctx2.exception.code, "month_closed")
        mv_id = self.conn.execute("SELECT id FROM retailer_moves WHERE month_id=? LIMIT 1", (mid,)).fetchone()["id"]
        with self.assertRaises(ApiError) as ctx3:
            S.void_move(self.conn, ADMIN, mv_id, "تعديل")
        self.assertEqual(ctx3.exception.code, "month_closed")
        # فتح الشهر التالي ثم تسجيل حركة بتاريخ في الشهر المقفل -> تُسجَّل في المفتوح مع تحذير V10
        nxt = S.open_next_month(self.conn, ADMIN)["month_id"]
        res = S.add_print(self.conn, ADMIN, "2026-12-10", self.d(100), 100)
        self.assertTrue(any("V10" in w for w in res["warnings"]))
        row = self.conn.execute("SELECT month_id FROM print_batches WHERE id=?", (res["id"],)).fetchone()
        self.assertEqual(row["month_id"], nxt)

    # 6. تطابق مبيعات شهر مع سابقه بالريال يظهر تنبيه V6
    def test_06_duplicate_revenue_alert_v6(self):
        mid = S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01", {self.d(100): 500}, {self.d(100): 85})["month_id"]
        S.direct_sale(self.conn, ADMIN, "2026-12-15", [{"denomination_id": self.d(100), "qty": 100}])
        S.set_counts(self.conn, ADMIN, mid, {self.d(100): 400})
        S.close_month(self.conn, ADMIN, mid)
        m2 = S.open_next_month(self.conn, ADMIN)["month_id"]
        S.direct_sale(self.conn, ADMIN, "2027-01-15", [{"denomination_id": self.d(100), "qty": 100}])
        S.set_counts(self.conn, ADMIN, m2, {self.d(100): 300})
        sh2 = E.month_sheet(self.conn, m2)
        v6 = [a for a in sh2["alerts"] if a["code"] == "V6"]
        self.assertTrue(v6 and v6[0]["level"] == "red")
        with self.assertRaises(ApiError) as ctx:
            S.close_month(self.conn, ADMIN, m2)
        self.assertEqual(ctx.exception.code, "note_required")

    # 7. شهر بربح سالب: حصة الشريك صفر والعجز يُرحَّل للشهر التالي
    def test_07_deficit_carry_forward(self):
        mid = S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01", {self.d(100): 500}, {self.d(100): 100})["month_id"]
        S.direct_sale(self.conn, ADMIN, "2026-12-05", [{"denomination_id": self.d(100), "qty": 100}])  # 10,000
        cat = self.conn.execute("SELECT id FROM expense_categories LIMIT 1").fetchone()["id"]
        S.add_expense(self.conn, ADMIN, "2026-12-10", cat, "معدات", 25000)
        S.set_counts(self.conn, ADMIN, mid, {self.d(100): 400})
        sh1 = E.month_sheet(self.conn, mid)
        self.assertEqual((sh1["income"]["distributable"], sh1["income"]["share_each"], sh1["income"]["carry_out"]),
                         (-15000, 0, -15000))
        S.close_month(self.conn, ADMIN, mid)
        m2 = S.open_next_month(self.conn, ADMIN)["month_id"]
        S.direct_sale(self.conn, ADMIN, "2027-01-05", [{"denomination_id": self.d(100), "qty": 300}])  # 30,000
        S.set_counts(self.conn, ADMIN, m2, {self.d(100): 100})
        sh2 = E.month_sheet(self.conn, m2)
        self.assertEqual((sh2["income"]["carry_in"], sh2["income"]["distributable"],
                          sh2["income"]["share_each"], sh2["income"]["carry_out"]),
                         (-15000, 15000, 5000, 0))

    # 8. مجموع «عند كل البقايل» = مجموع ما عند البقايل ويتغير عند المحاسبة والتسليم
    def test_08_retailer_totals_sync_to_month_sheet(self):
        mid = S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01", {self.d(100): 1000}, {self.d(100): 85})["month_id"]
        r1 = S.create_retailer(self.conn, ADMIN, "ب1")["id"]
        r2 = S.create_retailer(self.conn, ADMIN, "ب2")["id"]
        S.deliver(self.conn, ADMIN, r1, "2026-12-02", [{"denomination_id": self.d(100), "qty": 200}])
        S.deliver(self.conn, ADMIN, r2, "2026-12-03", [{"denomination_id": self.d(100), "qty": 150}])
        S.settle(self.conn, ADMIN, r1, "2026-12-10", [{"denomination_id": self.d(100), "qty": 50}])
        S.return_cards(self.conn, ADMIN, r2, "2026-12-11", [{"denomination_id": self.d(100), "qty": 20}])
        ov = E.retailers_overview(self.conn)
        tot_ret = sum(r["stock"].get(self.d(100), 0) for r in ov)
        ln = next(x for x in E.month_sheet(self.conn, mid)["lines"] if x["value"] == 100)
        self.assertEqual((tot_ret, ln["F"]), (280, 280))

    # 9. إلغاء حركة يترك أثراً في سجل التعديلات ولا يحذفها (V11)
    def test_09_void_keeps_audit_trail(self):
        S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01", {self.d(100): 100}, {self.d(100): 85})
        pid = S.add_print(self.conn, ADMIN, "2026-12-02", self.d(100), 50)["id"]
        with self.assertRaises(ApiError):
            S.void_print(self.conn, ADMIN, pid, "")
        S.void_print(self.conn, ADMIN, pid, "تكرار إدخال")
        row = self.conn.execute("SELECT voided, void_reason FROM print_batches WHERE id=?", (pid,)).fetchone()
        self.assertEqual((row["voided"], row["void_reason"]), (1, "تكرار إدخال"))
        log = R.audit_log_list(self.conn, entity="print_batch")
        self.assertTrue(any(e["action"] == "void" and e["reason"] == "تكرار إدخال" for e in log))

    # 10. تقرير الشهر المقفل لا يتغير إذا تغير سعر الشهر التالي
    def test_10_closed_report_immutable_when_next_price_changes(self):
        mid, _, _ = self._setup_example_4_7()
        S.close_month(self.conn, ADMIN, mid)
        before_rep = R.month_report(self.conn, mid)
        m2 = S.open_next_month(self.conn, ADMIN)["month_id"]
        S.set_prices(self.conn, ADMIN, m2, {self.d(100): 110}, confirm=True)
        S.save_denomination(self.conn, ADMIN, self.d(100), label="فئة 100 المعدلة")
        after_rep = R.month_report(self.conn, mid)
        self.assertEqual(before_rep["sheet"]["totals"], after_rep["sheet"]["totals"])
        self.assertEqual(before_rep["sheet"]["income"], after_rep["sheet"]["income"])

    # ضوابط إضافية: V3, V7, V8, V9, V12, V13, V14, V15، تخطي شهر بوجود عند البقايل فقط، إعادة الفتح، الديون، CSV
    def test_rules_v3_v7_v8_v9_v12_v13_v14_v15_and_reopen(self):
        # V13: رفض القيم السالبة وغير الصحيحة
        with self.assertRaises(ApiError):
            S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01", {self.d(100): -1}, {})
        with self.assertRaises(ApiError):
            S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01", {self.d(100): 10.5}, {})

        mid = S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01", {self.d(100): 0}, {self.d(100): 85})["month_id"]
        # V3: لا يفتح تالٍ قبل إقفال الحالي
        with self.assertRaises(ApiError) as ctx:
            S.open_next_month(self.conn, ADMIN)
        self.assertEqual(ctx.exception.code, "previous_not_closed")

        # بقالة عندها مخزون بينما عندي=0 -> اختبار تخطي شهر لاحقاً (تحقق إصلاحنا!)
        rid = S.create_retailer(self.conn, ADMIN, "بقالة قديمة")["id"]
        S.add_opening(self.conn, ADMIN, rid, "2026-12-01", [{"denomination_id": self.d(100), "qty": 100}])
        # V14: نشاط في 500 بدون سعر يمنع الإقفال
        S.add_print(self.conn, ADMIN, "2026-12-05", self.d(500), 10)
        S.set_counts(self.conn, ADMIN, mid, {self.d(100): 0, self.d(500): 10})
        # هنا 500 متاح 10 ومعدود 10 -> sold=0 لكن printed=10 -> activity=True -> V14
        sh = E.month_sheet(self.conn, mid)
        self.assertTrue(any(a["code"] == "V14" for a in sh["blockers"]))
        S.set_prices(self.conn, ADMIN, mid, {self.d(500): 450})

        # V15: تسليم أكثر من المتوقع عندي
        res_del = S.deliver(self.conn, ADMIN, rid, "2026-12-06", [{"denomination_id": self.d(500), "qty": 15}])
        self.assertTrue(any("V15" in w for w in res_del["warnings"]))
        # نعيدها قبل الإقفال حتى لا يكون المباع سالباً
        S.return_cards(self.conn, ADMIN, rid, "2026-12-06", [{"denomination_id": self.d(500), "qty": 15}])

        # V9: مصروف مكرر
        cat = self.conn.execute("SELECT id FROM expense_categories LIMIT 1").fetchone()["id"]
        S.add_expense(self.conn, ADMIN, "2026-12-10", cat, "فاتورة", 5000)
        e2 = S.add_expense(self.conn, ADMIN, "2026-12-12", cat, "فاتورة", 5000)
        self.assertTrue(any("V9" in w for w in e2["warnings"]))

        # دين وسداده يظهر في سداد ديون الشهر
        did = S.add_debt(self.conn, ADMIN, "مورد قديم", 20000, "2025-01-01")["id"]
        S.pay_debt(self.conn, ADMIN, did, "2026-12-15", 4000)
        self.assertEqual(E.month_sheet(self.conn, mid)["income"]["debt_payment"], 4000)

        S.close_month(self.conn, ADMIN, mid)

        # V3: تخطي يناير 2027 إلى فبراير 2027 عندما عندي=0 وعند البقايل=100
        res_skip = S.open_next_month(self.conn, ADMIN, 2027, 2)
        self.assertEqual(len(res_skip["auto_closed"]), 1)
        jan = E.month_by_ym(self.conn, 2027, 1)
        self.assertEqual(jan["status"], "closed")
        self.assertTrue(jan["auto_closed"])
        m2 = res_skip["month_id"]

        # V8: تغيير السعر بأكثر من 10% يتطلب تأكيداً
        with self.assertRaises(ApiError) as ctx_v8:
            S.set_prices(self.conn, ADMIN, m2, {self.d(100): 120})
        self.assertEqual(ctx_v8.exception.code, "needs_confirm")
        S.set_prices(self.conn, ADMIN, m2, {self.d(100): 120}, confirm=True)

        # إعادة فتح الشهر إذا كان الشهر اللاحق فيه حركة ملغاة فقط -> يجب رفضه بدل خطأ FK!
        pid = S.add_print(self.conn, ADMIN, "2027-02-02", self.d(100), 10)["id"]
        S.void_print(self.conn, ADMIN, pid, "اختبار")
        with self.assertRaises(ApiError) as ctx_reopen:
            S.reopen_month(self.conn, ADMIN, jan["id"], "مراجعة")
        self.assertEqual(ctx_reopen.exception.code, "has_later_month")

        # V12: بقالة لم تحاسب منذ > 30 يوماً
        ov_future = E.retailers_overview(self.conn, today=datetime.date(2027, 3, 1))
        self.assertTrue(any(r["id"] == rid and r["stale"] for r in ov_future))

        # V7: انحراف المباع > 40% عن متوسط الأشهر السابقة
        # أغلق شهر فبراير بمباع 100 ثم مارس بمباع 10
        S.add_print(self.conn, ADMIN, "2027-02-05", self.d(100), 100)
        S.direct_sale(self.conn, ADMIN, "2027-02-06", [{"denomination_id": self.d(100), "qty": 100}])
        S.set_counts(self.conn, ADMIN, m2, {self.d(100): 0, self.d(500): 10})
        S.close_month(self.conn, ADMIN, m2)
        m3 = S.open_next_month(self.conn, ADMIN)["month_id"]
        S.add_print(self.conn, ADMIN, "2027-03-05", self.d(100), 10)
        S.direct_sale(self.conn, ADMIN, "2027-03-06", [{"denomination_id": self.d(100), "qty": 10}])
        S.set_counts(self.conn, ADMIN, m3, {self.d(100): 0, self.d(500): 10})
        sh3 = E.month_sheet(self.conn, m3)
        self.assertTrue(any(a["code"] == "V7" for a in sh3["alerts"]))

    def test_csv_formula_injection_and_bom(self):
        S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01", {self.d(100): 10}, {self.d(100): 85})
        cat = self.conn.execute("SELECT id FROM expense_categories LIMIT 1").fetchone()["id"]
        S.add_expense(self.conn, ADMIN, "2026-12-02", cat, "=CMD|'/C calc'!A0", 500, payee="+evil")
        raw = R.export_expenses(self.conn, 2026, 12)
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        text = raw.decode("utf-8-sig")
        self.assertIn("'=CMD", text)
        self.assertIn("'+evil", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
