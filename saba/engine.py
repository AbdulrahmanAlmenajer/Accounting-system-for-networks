"""المحرك الحسابي: معادلات القسم 4 والتنبيهات V1–V15. قراءة فقط، لا يكتب في القاعدة.

الرموز (القسم 4.2):
  A1 عندي أول الشهر      A2 عند البقايل أول الشهر      B المطبوع      C التسويات
  D = A1 + A2 + B − C    (المتاح)
  E متبقي عندي (جرد)     F متبقي عند البقايل (آلي)     G = E + F
  H = D − G  (المباع)    P السعر                       M = تقريب(H × P)
"""
import calendar
import datetime

from .db import get_setting

# ---------------------------------------------------------------- تواريخ وأرقام


def ym_next(y, m):
    return (y + 1, 1) if m == 12 else (y, m + 1)


def ym_prev(y, m):
    return (y - 1, 12) if m == 1 else (y, m - 1)


def ym_index(y, m):
    return y * 12 + (m - 1)


def last_day(y, m):
    return f"{y:04d}-{m:02d}-{calendar.monthrange(y, m)[1]:02d}"


def first_day(y, m):
    return f"{y:04d}-{m:02d}-01"


def round_amount(qty, price_x100):
    """تقريب نصف-لأعلى بالأعداد الصحيحة (الكميات والأسعار موجبة)."""
    return (qty * price_x100 + 50) // 100


def fmt(n):
    return f"{n:,}"


def price_str(p):
    if p is None:
        return "—"
    return f"{p // 100}" + (f".{p % 100:02d}".rstrip("0") if p % 100 else "")


# ---------------------------------------------------------------- الأشهر


def _d(row):
    return dict(row) if row is not None else None


def month_row(conn, month_id):
    return _d(conn.execute("SELECT * FROM months WHERE id=?", (month_id,)).fetchone())


def month_by_ym(conn, y, m):
    return _d(conn.execute("SELECT * FROM months WHERE year=? AND month=?", (y, m)).fetchone())


def open_month(conn):
    return _d(conn.execute("SELECT * FROM months WHERE status='open' ORDER BY year DESC, month DESC LIMIT 1").fetchone())


def last_month(conn):
    return _d(conn.execute("SELECT * FROM months ORDER BY year DESC, month DESC LIMIT 1").fetchone())


def first_month(conn):
    return _d(conn.execute("SELECT * FROM months ORDER BY year, month LIMIT 1").fetchone())


def list_months(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM months ORDER BY year, month")]


def prev_month_of(conn, month):
    return month_by_ym(conn, *ym_prev(month["year"], month["month"]))


def month_start(month):
    return first_day(month["year"], month["month"])


def denominations(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM denominations ORDER BY sort, value_yer")]


# ---------------------------------------------------------------- تجميعات


def _by_denom(conn, sql, params=()):
    return {r[0]: r[1] for r in conn.execute(sql, params)}


def printed_by_denom(conn, month_id):
    return _by_denom(
        conn,
        "SELECT denomination_id, SUM(qty) FROM print_batches WHERE month_id=? AND voided=0 GROUP BY 1",
        (month_id,),
    )


def adjustments_by_denom(conn, month_id):
    return _by_denom(
        conn,
        "SELECT denomination_id, SUM(qty) FROM card_adjustments WHERE month_id=? AND voided=0 GROUP BY 1",
        (month_id,),
    )


def counts_by_denom(conn, month_id):
    return _by_denom(conn, "SELECT denomination_id, hand_counted FROM month_counts WHERE month_id=?", (month_id,))


def prices_by_denom(conn, month_id):
    return {
        r["denomination_id"]: (r["price_x100"], bool(r["suggested"]))
        for r in conn.execute("SELECT * FROM month_prices WHERE month_id=?", (month_id,))
    }


def retailer_stock_totals(conn, upto_month_id):
    """F: مجموع ما عند كل البقايل من كل فئة (يشمل غير النشطين) حتى نهاية الشهر المحدد."""
    return _by_denom(
        conn,
        "SELECT denomination_id, SUM(CASE type WHEN 'opening' THEN qty WHEN 'deliver' THEN qty "
        "WHEN 'settle' THEN -qty WHEN 'return' THEN -qty ELSE 0 END) "
        "FROM retailer_moves WHERE voided=0 AND denomination_id IS NOT NULL AND month_id<=? GROUP BY 1",
        (upto_month_id,),
    )


def month_move_totals(conn, month_id):
    out = {}
    for r in conn.execute(
        "SELECT denomination_id d, type t, SUM(qty) q FROM retailer_moves "
        "WHERE month_id=? AND voided=0 AND denomination_id IS NOT NULL "
        "AND type IN ('deliver','settle','return') GROUP BY 1,2",
        (month_id,),
    ):
        out.setdefault(r["d"], {})[r["t"]] = r["q"]
    return out


def opening_for(conn, month):
    """أول الشهر {denom: (عندي، عند البقايل)}: لقطة إقفال السابق، أو الجرد الافتتاحي في أول شهر (V2)."""
    prev = prev_month_of(conn, month)
    if prev is not None:
        if prev["status"] != "closed":
            raise RuntimeError("الشهر السابق غير مقفل")
        return {
            r["denomination_id"]: (r["hand_close"], r["ret_close"])
            for r in conn.execute(
                "SELECT denomination_id, hand_close, ret_close FROM month_close_lines WHERE month_id=?",
                (prev["id"],),
            )
        }
    hand = _by_denom(conn, "SELECT denomination_id, hand_qty FROM opening_balances")
    ret = _by_denom(
        conn,
        "SELECT denomination_id, SUM(qty) FROM retailer_moves WHERE type='opening' AND voided=0 "
        "AND denomination_id IS NOT NULL GROUP BY 1",
    )
    return {d: (hand.get(d, 0), ret.get(d, 0)) for d in set(hand) | set(ret)}


# ---------------------------------------------------------------- أسطر الفئات (4.2 و 4.4)


def _line(d, opening, B, C, E, F, mv, price):
    A1, A2 = opening
    deliv, sett, retn = mv.get("deliver", 0), mv.get("settle", 0), mv.get("return", 0)
    D = A1 + A2 + B - C
    idle = not any((A1, A2, B, C, deliv, sett, retn, F))
    e_auto = False
    if E is None and idle:
        E, e_auto = 0, True
    G = None if E is None else E + F
    H = None if G is None else D - G
    P, suggested = price if price else (None, False)
    M = round_amount(H, P) if (H is not None and H >= 0 and P is not None) else None
    expected = A1 + B - C - deliv + retn
    variance = None if E is None else expected - E
    activity = bool(B or C or deliv or sett or retn or (H not in (None, 0)))
    value = d["value_yer"]
    return {
        "denomination_id": d["id"], "value": value, "label": d["label"], "active": bool(d["active"]),
        "A1": A1, "A2": A2, "A": A1 + A2, "B": B, "C": C, "D": D,
        "E": E, "E_auto": e_auto, "F": F, "G": G, "H": H,
        "P": P, "P_suggested": suggested, "M": M,
        "delivered": deliv, "returned": retn, "settled": sett,
        "expected_hand": expected, "variance": variance,
        "unexplained_value": (round_amount(variance, P) if (variance and variance > 0 and P) else 0),
        "discount_pct": (round((1 - (P / 100) / value) * 100, 1) if P else None),
        "activity": activity,
    }


def live_lines(conn, month):
    mid = month["id"]
    opening = opening_for(conn, month)
    printed, adj = printed_by_denom(conn, mid), adjustments_by_denom(conn, mid)
    counts, ret = counts_by_denom(conn, mid), retailer_stock_totals(conn, mid)
    moves, prices = month_move_totals(conn, mid), prices_by_denom(conn, mid)
    lines = []
    for d in denominations(conn):
        i = d["id"]
        ln = _line(d, opening.get(i, (0, 0)), printed.get(i, 0), adj.get(i, 0), counts.get(i),
                   ret.get(i, 0), moves.get(i, {}), prices.get(i))
        has_data = any((ln["A"], ln["B"], ln["C"], ln["F"], ln["delivered"], ln["settled"], ln["returned"], ln["E"] or 0))
        if d["active"] or has_data:
            lines.append(ln)
    return lines


def closed_lines(conn, month):
    moves = month_move_totals(conn, month["id"])
    out = []
    for r in conn.execute(
        "SELECT l.*, d.value_yer, d.label, d.active FROM month_close_lines l "
        "JOIN denominations d ON d.id=l.denomination_id WHERE l.month_id=? ORDER BY d.sort, d.value_yer",
        (month["id"],),
    ):
        mv = moves.get(r["denomination_id"], {})
        P = r["price_x100"]
        value = r["value_yer"]
        E, F = r["hand_close"], r["ret_close"]
        var = r["variance"]
        out.append({
            "denomination_id": r["denomination_id"], "value": value, "label": r["label"], "active": bool(r["active"]),
            "A1": r["open_hand"], "A2": r["open_ret"], "A": r["open_hand"] + r["open_ret"],
            "B": r["printed"], "C": r["adj"],
            "D": r["open_hand"] + r["open_ret"] + r["printed"] - r["adj"],
            "E": E, "E_auto": False, "F": F, "G": E + F, "H": r["sold"],
            "P": P, "P_suggested": False, "M": r["amount"],
            "delivered": mv.get("deliver", 0), "returned": mv.get("return", 0), "settled": r["settled"],
            "expected_hand": E + var, "variance": var,
            "unexplained_value": (round_amount(var, P) if (var > 0 and P) else 0),
            "discount_pct": (round((1 - (P / 100) / value) * 100, 1) if P else None),
            "activity": bool(r["printed"] or r["adj"] or r["sold"] or mv),
        })
    return out


# ---------------------------------------------------------------- المال: قائمة الدخل (4.6)


def expenses_total(conn, year, month):
    return conn.execute(
        "SELECT COALESCE(SUM(amount),0) s FROM expenses WHERE due_year=? AND due_month=? AND voided=0",
        (year, month),
    ).fetchone()["s"]


def active_partners_count(conn):
    return conn.execute("SELECT COUNT(*) c FROM partners WHERE active=1").fetchone()["c"]


def distribution(distributable, partners_n, carry_deficit):
    """حصة الشريك والمُرحَّل للشهر التالي (4.6 وافتراضات 5 و6)."""
    if distributable > 0:
        if partners_n <= 0:
            return 0, distributable
        share = distributable // partners_n
        return share, distributable - share * partners_n
    if distributable < 0 and carry_deficit:
        return 0, distributable
    return 0, 0


def finance_row(conn, month_id):
    r = conn.execute("SELECT * FROM month_finance WHERE month_id=?", (month_id,)).fetchone()
    return dict(r) if r else {"month_id": month_id, "mgmt_salary": 0, "other_revenue": 0, "note": None}


def carry_in_for(conn, month):
    prev = prev_month_of(conn, month)
    if not prev:
        return 0
    r = conn.execute("SELECT carry_out FROM month_close_summary WHERE month_id=?", (prev["id"],)).fetchone()
    return r["carry_out"] if r else 0


def debt_payments_total(conn, month_id):
    return conn.execute(
        "SELECT COALESCE(SUM(amount),0) s FROM debt_payments WHERE month_id=? AND voided=0", (month_id,)
    ).fetchone()["s"]


def live_income(conn, month, sales):
    fin = finance_row(conn, month["id"])
    other = fin["other_revenue"]
    exp = expenses_total(conn, month["year"], month["month"])
    profit_before = sales + other - exp
    debt = debt_payments_total(conn, month["id"])
    gross = profit_before - fin["mgmt_salary"] - debt
    carry_in = carry_in_for(conn, month)
    distributable = gross + carry_in
    n = active_partners_count(conn)
    share, carry_out = distribution(distributable, n, get_setting(conn, "carry_deficit", "1") == "1")
    return {
        "sales": sales, "other_revenue": other, "expenses_total": exp,
        "profit_before_salary": profit_before, "mgmt_salary": fin["mgmt_salary"], "debt_payment": debt,
        "gross": gross, "carry_in": carry_in, "distributable": distributable,
        "partners_n": n, "share_each": share, "carry_out": carry_out, "note": fin.get("note"),
    }


def closed_income(conn, month):
    s = conn.execute("SELECT * FROM month_close_summary WHERE month_id=?", (month["id"],)).fetchone()
    s = dict(s)
    profit_before = s["revenue"] + s["other_revenue"] - s["expenses_total"]
    return {
        "sales": s["revenue"], "other_revenue": s["other_revenue"], "expenses_total": s["expenses_total"],
        "profit_before_salary": profit_before, "mgmt_salary": s["mgmt_salary"], "debt_payment": s["debt_payment"],
        "gross": profit_before - s["mgmt_salary"] - s["debt_payment"], "carry_in": s["carry_in"],
        "distributable": s["distributable"], "partners_n": s["partners_n"], "share_each": s["share_each"],
        "carry_out": s["carry_out"], "note": finance_row(conn, month["id"]).get("note"),
    }


# ---------------------------------------------------------------- البقايل (4.3 و 4.5)

_STOCK_SQL = (
    "SELECT retailer_id r, denomination_id d, SUM(CASE type WHEN 'opening' THEN qty WHEN 'deliver' THEN qty "
    "WHEN 'settle' THEN -qty WHEN 'return' THEN -qty ELSE 0 END) s "
    "FROM retailer_moves WHERE voided=0 AND denomination_id IS NOT NULL AND month_id<=? GROUP BY 1,2"
)


def retailers_overview(conn, upto_month_id=None, today=None, include_inactive=True):
    """كشف البقايل: ما عند كل بقالة من كل فئة، دينها، وآخر محاسبة (5.2)."""
    today = today or datetime.date.today()
    if upto_month_id is None:
        upto_month_id = 10**9
    stale_days = int(get_setting(conn, "stale_days", "30"))
    stock = {}
    for r in conn.execute(_STOCK_SQL, (upto_month_id,)):
        stock.setdefault(r["r"], {})[r["d"]] = r["s"]
    money = {
        r["retailer_id"]: (r["due"], r["paid"])
        for r in conn.execute(
            "SELECT retailer_id, SUM(amount_due) due, SUM(amount_paid) paid FROM retailer_moves "
            "WHERE voided=0 AND month_id<=? GROUP BY 1",
            (upto_month_id,),
        )
    }
    last_acc = _by_denom(
        conn,
        "SELECT retailer_id, MAX(move_date) FROM retailer_moves WHERE voided=0 AND month_id<=? "
        "AND type IN ('settle','payment') GROUP BY 1",
        (upto_month_id,),
    )
    first_mv = _by_denom(
        conn,
        "SELECT retailer_id, MIN(move_date) FROM retailer_moves WHERE voided=0 AND month_id<=? "
        "AND type IN ('opening','deliver') GROUP BY 1",
        (upto_month_id,),
    )
    quotas = {}
    for r in conn.execute("SELECT * FROM retailer_quota"):
        quotas.setdefault(r["retailer_id"], {})[r["denomination_id"]] = r["qty"]
    out = []
    for r in conn.execute("SELECT * FROM retailers ORDER BY is_direct, name"):
        if not include_inactive and not r["active"]:
            continue
        st = {d: q for d, q in stock.get(r["id"], {}).items()}
        due, paid = money.get(r["id"], (0, 0))
        total_cards = sum(st.values())
        ref = last_acc.get(r["id"]) or first_mv.get(r["id"])
        days = (today - datetime.date.fromisoformat(ref)).days if ref else None
        stale = bool(r["active"] and not r["is_direct"] and total_cards > 0 and days is not None and days > stale_days)
        out.append({
            "id": r["id"], "name": r["name"], "phone": r["phone"], "active": bool(r["active"]),
            "is_direct": bool(r["is_direct"]), "note": r["note"], "stock": st, "total_cards": total_cards,
            "due": due, "paid": paid, "debt": due - paid, "last_account_date": last_acc.get(r["id"]),
            "days_since": days, "stale": stale, "quota": quotas.get(r["id"], {}),
        })
    return out


def retailer_stock(conn, retailer_id, denomination_id, upto_month_id=10**9):
    r = conn.execute(
        "SELECT COALESCE(SUM(CASE type WHEN 'opening' THEN qty WHEN 'deliver' THEN qty "
        "WHEN 'settle' THEN -qty WHEN 'return' THEN -qty ELSE 0 END),0) s "
        "FROM retailer_moves WHERE voided=0 AND retailer_id=? AND denomination_id=? AND month_id<=?",
        (retailer_id, denomination_id, upto_month_id),
    ).fetchone()
    return r["s"]


# ---------------------------------------------------------------- التنبيهات (القسم 7)


def _alert(code, level, message, denomination_id=None, **extra):
    a = {"code": code, "level": level, "message": message, "denomination_id": denomination_id}
    a.update(extra)
    return a


def history_sold(conn, month, denomination_id, n=3):
    """مباع الفئة في آخر n أشهر مقفلة قبل الشهر المحدد."""
    rows = conn.execute(
        "SELECT l.sold FROM month_close_lines l JOIN months m ON m.id=l.month_id "
        "WHERE l.denomination_id=? AND m.status='closed' AND (m.year*12+m.month) < ? "
        "ORDER BY m.year DESC, m.month DESC LIMIT ?",
        (denomination_id, ym_index(month["year"], month["month"]) + 1, n),
    ).fetchall()
    return [r["sold"] for r in rows]


def build_alerts(conn, month, lines, income, today=None):
    live = month["status"] == "open"
    alerts = []
    for ln in lines:
        lab, did = ln["label"], ln["denomination_id"]
        if live and ln["E"] is None:
            alerts.append(_alert("COUNT", "block", f"أدخل «المتبقي عندك» للفئة {lab}", did))
        if ln["H"] is not None and ln["H"] < 0:
            alerts.append(_alert("V1", "block",
                                 f"المباع سالب في {lab}: إجمالي المتبقي يزيد على المتاح بـ {fmt(-ln['H'])} كرت. راجع الجرد.",
                                 did, amount=ln["H"]))
        if live and ln["activity"] and ln["P"] is None:
            alerts.append(_alert("V14", "block", f"السعر مفقود للفئة {lab} وفيها نشاط هذا الشهر", did))
        v = ln["variance"]
        if v:
            if v > 0:
                alerts.append(_alert("V5", "red",
                                     f"{lab}: {fmt(v)} كروت غير مبررة (قيمتها {fmt(ln['unexplained_value'])} ريال"
                                     + (f" بسعر {price_str(ln['P'])}" if ln["P"] else "") + ")",
                                     did, amount=v))
            else:
                alerts.append(_alert("V5", "red",
                                     f"{lab}: عندك {fmt(-v)} كرت زائدة عن المتوقع (خطأ عدّ أو تسليم لم يُسجَّل)",
                                     did, amount=v))
        if ln["expected_hand"] < 0:
            alerts.append(_alert("V15", "yellow",
                                 f"{lab}: سُلِّم للبقايل أكثر مما كان متاحاً عندك بـ {fmt(-ln['expected_hand'])} كرت", did))
        if ln["H"] is not None and ln["H"] >= 0:
            hist = [h for h in history_sold(conn, month, did) if h is not None]
            if hist:
                avg = sum(hist) / len(hist)
                pct = int(get_setting(conn, "v7_pct", "40"))
                if avg > 0 and abs(ln["H"] - avg) / avg * 100 > pct:
                    alerts.append(_alert("V7", "yellow",
                                         f"{lab}: المباع {fmt(ln['H'])} يبعد أكثر من {pct}% عن متوسط آخر {len(hist)} أشهر ({fmt(round(avg))})",
                                         did))
    # V6: تطابق الإيراد بالريال مع الشهر السابق
    prev = prev_month_of(conn, month)
    if prev and income["sales"] > 0:
        ps = conn.execute("SELECT revenue FROM month_close_summary WHERE month_id=?", (prev["id"],)).fetchone()
        if ps and ps["revenue"] == income["sales"]:
            alerts.append(_alert("V6", "red",
                                 f"مبيعات الشهر ({fmt(income['sales'])} ريال) مطابقة بالريال لمبيعات الشهر السابق: تحقق من أنها ليست منسوخة بالخطأ"))
    # V9: مصروف مكرر
    for r in conn.execute(
        "SELECT c.name, e.amount, COUNT(*) n FROM expenses e JOIN expense_categories c ON c.id=e.category_id "
        "WHERE e.due_year=? AND e.due_month=? AND e.voided=0 GROUP BY e.category_id, e.amount HAVING n>1",
        (month["year"], month["month"]),
    ):
        alerts.append(_alert("V9", "yellow", f"مصروف مكرر: {r['name']} بمبلغ {fmt(r['amount'])} ({r['n']} مرات)"))
    # V12: بقايل لم يحاسبوا
    if live:
        stale_days = get_setting(conn, "stale_days", "30")
        for r in retailers_overview(conn, today=today):
            if r["stale"]:
                alerts.append(_alert("V12", "yellow",
                                     f"البقالة «{r['name']}» لم تحاسب منذ {r['days_since']} يوماً (الحد {stale_days})",
                                     retailer_id=r["id"]))
    return alerts


# ---------------------------------------------------------------- ورقة الشهر


def month_sheet(conn, month_id, today=None):
    month = month_row(conn, month_id)
    if not month:
        return None
    closed = month["status"] == "closed"
    lines = closed_lines(conn, month) if closed else live_lines(conn, month)
    sales = sum(ln["M"] or 0 for ln in lines)
    income = closed_income(conn, month) if closed else live_income(conn, month, sales)
    alerts = build_alerts(conn, month, lines, income, today)
    blockers = [a for a in alerts if a["level"] == "block"]
    reds = [a for a in alerts if a["level"] == "red"]
    used = [ln for ln in lines if ln["activity"] or ln["A"] or ln["F"] or ln["E"]]
    prices_ok = all(ln["P"] is not None for ln in used)
    counts_ok = not any(a["code"] == "COUNT" for a in alerts)
    exp_n = conn.execute(
        "SELECT COUNT(*) c FROM expenses WHERE due_year=? AND due_month=? AND voided=0", (month["year"], month["month"])
    ).fetchone()["c"]

    def st(done, optional=False):
        return "done" if done else ("optional" if optional else "todo")

    steps = [
        {"n": 1, "title": "الأسعار", "status": st(prices_ok)},
        {"n": 2, "title": "المطبوع والتسويات", "status": st(any(ln["B"] or ln["C"] for ln in lines), True)},
        {"n": 3, "title": "الجرد", "status": st(counts_ok)},
        {"n": 4, "title": "المخروج", "status": st(exp_n > 0, True)},
        {"n": 5, "title": "راتب الإدارة", "status": st(income["mgmt_salary"] > 0, True)},
        {"n": 6, "title": "المراجعة والإقفال", "status": st(closed)},
    ]
    tot = {k: sum((ln[k] or 0) for ln in lines) for k in ("A1", "A2", "A", "B", "C", "D", "F", "M")}
    tot["E"] = sum((ln["E"] or 0) for ln in lines)
    tot["G"] = sum((ln["G"] or 0) for ln in lines)
    tot["H"] = sum((ln["H"] or 0) for ln in lines)
    tot["variance"] = sum((ln["variance"] or 0) for ln in lines)
    return {
        "month": month, "lines": lines, "totals": tot, "income": income, "alerts": alerts, "steps": steps,
        "can_close": (not closed) and not blockers, "blockers": blockers,
        "needs_note": bool(reds) and not closed, "closed": closed,
    }
