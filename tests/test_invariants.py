"""اختبار الثوابت المحاسبية على بيانات عشوائية، مقابل نموذج مستقل (oracle) لحركة الكروت الفيزيائية.

النموذج لا يستعمل أي دالة من المحرك: يتتبع اليد والبقايل بالأعداد مباشرة. إن اتفق مع النظام في كل شهر
فالمعادلات (4.2) وفرق الجرد (4.4) وسلسلة الأرصدة وتوزيع الأرباح (4.6) سليمة على حالات لم أكتبها يدوياً.
"""
import random
import unittest

from helpers import ADMIN, DbCase, E, S  # noqa: F401
from saba.errors import ApiError


class RandomMonths(DbCase):
    SEEDS = (1, 7, 42, 2026, 31337)

    def run_seed(self, seed):
        rnd = random.Random(seed)
        values = (100, 200, 250)
        prices = {100: 85, 200: 180, 250: 220}
        hand = {v: rnd.randint(0, 3000) for v in values}
        mid = S.setup(self.conn, ADMIN, 2026, 12, "2026-12-01",
                      {self.d(v): hand[v] for v in values}, {self.d(v): prices[v] for v in values})["month_id"]
        rets = [S.create_retailer(self.conn, ADMIN, f"ب{i}")["id"] for i in range(3)]
        ret = {r: {v: 0 for v in values} for r in rets}
        for r in rets:  # أرصدة افتتاحية عشوائية عند البقايل
            q = {v: rnd.randint(0, 400) for v in values}
            items = [{"denomination_id": self.d(v), "qty": q[v]} for v in values if q[v]]
            if items:
                S.add_opening(self.conn, ADMIN, r, "2026-12-01", items)
            for v in values:
                ret[r][v] += q[v]
        carry = 0
        year, month = 2026, 12
        partners = 3
        for m_index in range(4):
            sold = {v: 0 for v in values}
            printed = {v: 0 for v in values}
            adjusted = {v: 0 for v in values}
            day = lambda: f"{year:04d}-{month:02d}-{rnd.randint(1, 28):02d}"  # noqa: E731
            for _ in range(rnd.randint(20, 45)):
                op = rnd.choice(("print", "adjust", "deliver", "settle", "return", "direct"))
                v = rnd.choice(values)
                did = self.d(v)
                r = rnd.choice(rets)
                try:
                    if op == "print":
                        q = rnd.randint(1, 800)
                        S.add_print(self.conn, ADMIN, day(), did, q)
                        hand[v] += q
                        printed[v] += q
                    elif op == "adjust" and hand[v] > 0:
                        q = rnd.randint(1, min(hand[v], 30))
                        S.add_adjustment(self.conn, ADMIN, day(), did, q, rnd.choice(S.ADJ_REASONS))
                        hand[v] -= q
                        adjusted[v] += q
                    elif op == "deliver" and hand[v] > 0:
                        q = rnd.randint(1, min(hand[v], 500))
                        S.deliver(self.conn, ADMIN, r, day(), [{"denomination_id": did, "qty": q}])
                        hand[v] -= q
                        ret[r][v] += q
                    elif op == "settle" and ret[r][v] > 0:
                        q = rnd.randint(1, ret[r][v])
                        S.settle(self.conn, ADMIN, r, day(), [{"denomination_id": did, "qty": q}],
                                 paid=rnd.choice((None, 0, 100)))
                        ret[r][v] -= q
                        sold[v] += q
                    elif op == "return" and ret[r][v] > 0:
                        q = rnd.randint(1, ret[r][v])
                        S.return_cards(self.conn, ADMIN, r, day(), [{"denomination_id": did, "qty": q}])
                        ret[r][v] -= q
                        hand[v] += q
                    elif op == "direct" and hand[v] > 0:
                        q = rnd.randint(1, min(hand[v], 100))
                        S.direct_sale(self.conn, ADMIN, day(), [{"denomination_id": did, "qty": q}])
                        hand[v] -= q
                        sold[v] += q
                except ApiError as e:  # لا يجوز أن يرفض النظام حركة صالحة بحسب النموذج
                    self.fail(f"seed={seed} op={op} رُفضت حركة صالحة: {e.message}")
            # مصروفات وراتب عشوائيان
            cat = self.conn.execute("SELECT id FROM expense_categories LIMIT 1").fetchone()["id"]
            expenses = 0
            for _ in range(rnd.randint(0, 3)):
                amt = rnd.randint(1000, 90000)
                S.add_expense(self.conn, ADMIN, f"{year:04d}-{month:02d}-10", cat, "م", amt)
                expenses += amt
            salary = rnd.choice((0, 15000, 30000))
            mo = E.open_month(self.conn)
            S.set_finance(self.conn, ADMIN, mo["id"], {"mgmt_salary": salary})
            S.set_counts(self.conn, ADMIN, mo["id"], {self.d(v): hand[v] for v in values})

            sh = E.month_sheet(self.conn, mo["id"])
            self.assertEqual(sh["blockers"], [], f"seed={seed} m={m_index}")
            revenue = 0
            for v in values:
                ln = next(x for x in sh["lines"] if x["value"] == v)
                self.assertEqual(ln["H"], sold[v], f"seed={seed} m={m_index} v={v}: المباع")
                self.assertEqual(ln["variance"], 0, f"seed={seed} m={m_index} v={v}: فرق الجرد")
                self.assertEqual(ln["F"], sum(ret[r][v] for r in rets), f"seed={seed}: عند البقايل")
                self.assertEqual(ln["B"], printed[v])
                self.assertEqual(ln["C"], adjusted[v])
                self.assertEqual(ln["M"], (sold[v] * prices[v] * 100 + 50) // 100)
                revenue += sold[v] * prices[v]
            gross = revenue - expenses - salary
            dist = gross + carry
            if dist > 0:
                share, carry_out = dist // partners, dist - (dist // partners) * partners
            else:
                share, carry_out = 0, dist
            inc = sh["income"]
            self.assertEqual((inc["sales"], inc["distributable"], inc["share_each"], inc["carry_out"]),
                             (revenue, dist, share, carry_out), f"seed={seed} m={m_index}")
            self.assertEqual(inc["share_each"] * partners + (inc["carry_out"] if dist > 0 else 0), max(dist, 0))
            S.close_month(self.conn, ADMIN, mo["id"])
            carry = carry_out
            # الشهر المقفل يطابق لقطته
            closed = E.month_sheet(self.conn, mo["id"])
            self.assertEqual(closed["totals"]["M"], revenue)
            self.assertEqual(closed["income"]["distributable"], dist)
            year, month = E.ym_next(year, month)
            nxt = S.open_next_month(self.conn, ADMIN)["month_id"]
            nsh = E.month_sheet(self.conn, nxt)
            for v in values:  # سلسلة الأرصدة متصلة (الخطأ 4 و7)
                ln = next(x for x in nsh["lines"] if x["value"] == v)
                self.assertEqual((ln["A1"], ln["A2"]), (hand[v], sum(ret[r][v] for r in rets)),
                                 f"seed={seed} m={m_index} v={v}: أول الشهر")
            self.assertEqual(nsh["income"]["carry_in"], carry)

    def test_random_seeds(self):
        for seed in self.SEEDS:
            with self.subTest(seed=seed):
                self.tearDown()
                self.setUp()
                self.run_seed(seed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
