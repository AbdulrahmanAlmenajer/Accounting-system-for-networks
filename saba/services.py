"""عمليات الكتابة. كل دالة عامة معاملة واحدة (كل شيء أو لا شيء) وتسجّل في audit_log.

القواعد المطبَّقة هنا: V2 V3 V4 V8 V10 V11 V13 V15 + الإقفال وإعادة الفتح.
"""
import json

from . import auth
from . import engine as E
from .db import get_setting, now, set_setting, tx
from .errors import (ApiError, as_date, as_int, as_price_x100, as_reason, as_text, bad, conflict, not_found,
                     unprocessable)

ADJ_REASONS = ("test", "gift", "damaged", "lost", "other")
PARTNER_TYPES = ("cash_in", "work_in", "withdrawal")


# ---------------------------------------------------------------- مساعدات


def audit(conn, user, entity, entity_id, action, before=None, after=None, reason=None):
    def dump(x):
        return json.dumps(x, ensure_ascii=False, default=str) if x is not None else None

    conn.execute(
        "INSERT INTO audit_log(ts,user_id,username,entity,entity_id,action,before,after,reason) VALUES(?,?,?,?,?,?,?,?,?)",
        (now(), user["id"] if user else None, user["username"] if user else None, entity,
         None if entity_id is None else str(entity_id), action, dump(before), dump(after), reason),
    )


def _uid(user):
    return user["id"] if user else None


def require_open_month(conn):
    m = E.open_month(conn)
    if not m:
        if E.last_month(conn) is None:
            raise ApiError(409, "أكمل الإعداد الأول (الجرد الافتتاحي) أولاً", "setup_required")
        raise ApiError(409, "لا يوجد شهر مفتوح: افتح الشهر التالي أولاً", "no_open_month")
    return m


def require_mutable_month(conn, month_id):
    m = E.month_row(conn, month_id)
    if not m:
        raise not_found("الشهر غير موجود")
    if m["status"] != "open":
        raise conflict("الشهر مقفل ولا يقبل التعديل (V10). أعد فتحه بسبب مسجَّل إن لزم", "month_closed")
    return m


def check_date(month, date):
    """تاريخ القطع (القسم 6) وV10: يُرجع قائمة تحذيرات."""
    if date > month["cutoff_date"]:
        raise unprocessable(
            f"التاريخ {date} بعد تاريخ القطع ({month['cutoff_date']}) للشهر المفتوح. أقفل الشهر أولاً ثم افتح الذي بعده.",
            "after_cutoff",
        )
    if date < E.month_start(month):
        return [f"التاريخ {date} يقع في شهر مقفل (V10): سُجِّلت الحركة في الشهر المفتوح {month['year']}/{month['month']:02d}"]
    return []


def _denom(conn, did):
    did = as_int(did, "الفئة", 1)
    r = conn.execute("SELECT * FROM denominations WHERE id=?", (did,)).fetchone()
    if not r:
        raise bad("فئة غير موجودة")
    return dict(r)


def _items(conn, items, name="الأصناف"):
    """يدمج بنود (فئة، كمية) المتكررة ويحذف الأصفار."""
    if not isinstance(items, list):
        raise bad(f"{name}: قائمة مطلوبة")
    agg = {}
    for it in items:
        if not isinstance(it, dict):
            raise bad(f"{name}: بند غير صالح")
        q = as_int(it.get("qty", 0), "الكمية", 0)
        d = _denom(conn, it.get("denomination_id"))
        if q > 0:
            agg[d["id"]] = agg.get(d["id"], 0) + q
    return agg


def _row(conn, table, rid):
    r = conn.execute(f"SELECT * FROM {table} WHERE id=?", (rid,)).fetchone()
    return dict(r) if r else None


def _v15_warnings(conn, month, denom_ids):
    out = []
    for ln in E.live_lines(conn, month):
        if ln["denomination_id"] in denom_ids and ln["expected_hand"] < 0:
            out.append(f"V15 {ln['label']}: المسلَّم للبقايل يزيد على المتوقع عندك بـ {-ln['expected_hand']} كرت")
    return out


# ---------------------------------------------------------------- الإعداد الأول والجرد الافتتاحي


def setup(conn, user, year, month, as_of, hand, prices):
    year = as_int(year, "السنة", 2000, 2200)
    month = as_int(month, "الشهر", 1, 12)
    as_of = as_date(as_of, "تاريخ الجرد")
    if as_of > E.last_day(year, month):
        raise bad("تاريخ الجرد بعد نهاية الشهر الأول")
    hand = hand or {}
    prices = prices or {}
    with tx(conn):
        if E.last_month(conn):
            raise conflict("تم الإعداد الأول سابقاً", "already_setup")
        denoms = {d["id"]: d for d in E.denominations(conn)}
        mid = _create_month(conn, year, month, copy_prices=False)
        for k, v in hand.items():
            did = as_int(k, "الفئة", 1)
            if did not in denoms:
                raise bad("فئة غير موجودة")
            conn.execute("INSERT INTO opening_balances(denomination_id,hand_qty,as_of) VALUES(?,?,?)",
                         (did, as_int(v, "الكمية", 0), as_date(as_of)))
        for k, v in prices.items():
            did = as_int(k, "الفئة", 1)
            if did not in denoms:
                raise bad("فئة غير موجودة")
            if v not in (None, ""):
                conn.execute("INSERT INTO month_prices(month_id,denomination_id,price_x100,suggested) VALUES(?,?,?,0)",
                             (mid, did, as_price_x100(v)))
        audit(conn, user, "setup", mid, "create", after={"year": year, "month": month, "as_of": as_of, "hand": hand})
    return {"month_id": mid}


def update_opening(conn, user, hand):
    """الجرد الافتتاحي لا يُعدَّل إلا ما دام الشهر الأول مفتوحاً (القسم 4.2 / V2)."""
    with tx(conn):
        first = E.first_month(conn)
        if not first:
            raise ApiError(409, "أكمل الإعداد الأول أولاً", "setup_required")
        if first["status"] != "open":
            raise conflict("الشهر الأول مقفل: الجرد الافتتاحي ثابت", "month_closed")
        before = {r["denomination_id"]: r["hand_qty"] for r in conn.execute("SELECT * FROM opening_balances")}
        as_of = conn.execute("SELECT MIN(as_of) a FROM opening_balances").fetchone()["a"] or E.first_day(first["year"], first["month"])
        for k, v in (hand or {}).items():
            did = _denom(conn, k)["id"]
            conn.execute(
                "INSERT INTO opening_balances(denomination_id,hand_qty,as_of) VALUES(?,?,?) "
                "ON CONFLICT(denomination_id) DO UPDATE SET hand_qty=excluded.hand_qty",
                (did, as_int(v, "الكمية", 0), as_of),
            )
        after = {r["denomination_id"]: r["hand_qty"] for r in conn.execute("SELECT * FROM opening_balances")}
        audit(conn, user, "opening_balances", None, "update", before, after)
    return {"ok": True}


# ---------------------------------------------------------------- الأشهر


def _create_month(conn, year, month, copy_prices=True, salary=None):
    prev = E.month_by_ym(conn, *E.ym_prev(year, month))
    cur = conn.execute(
        "INSERT INTO months(year,month,status,cutoff_date) VALUES(?,?,'open',?)", (year, month, E.last_day(year, month))
    )
    mid = cur.lastrowid
    if copy_prices and prev:
        conn.execute(
            "INSERT INTO month_prices(month_id,denomination_id,price_x100,suggested) "
            "SELECT ?, denomination_id, price_x100, 1 FROM month_prices WHERE month_id=?",
            (mid, prev["id"]),
        )
    if salary is None:
        salary = int(get_setting(conn, "default_mgmt_salary", "0"))
    conn.execute("INSERT INTO month_finance(month_id,mgmt_salary,other_revenue) VALUES(?,?,0)", (mid, salary))
    return mid


def open_next_month(conn, user, year=None, month=None):
    """V3: لا يُفتح شهر قبل إقفال السابق، ولا يُتخطى شهر (الوسيط يُنشأ ويُقفل بأصفار)."""
    with tx(conn):
        last = E.last_month(conn)
        if not last:
            raise ApiError(409, "أكمل الإعداد الأول أولاً", "setup_required")
        if last["status"] != "closed":
            raise conflict("أقفل الشهر المفتوح أولاً (V3)", "previous_not_closed")
        ny, nm = E.ym_next(last["year"], last["month"])
        if year is None or month is None:
            ty, tm = ny, nm
        else:
            ty, tm = as_int(year, "السنة", 2000, 2200), as_int(month, "الشهر", 1, 12)
        if E.ym_index(ty, tm) < E.ym_index(ny, nm):
            raise conflict("هذا الشهر سابق لآخر شهر مقفل", "month_exists")
        created = []
        while (ny, nm) != (ty, tm):
            if E.expenses_total(conn, ny, nm):
                raise unprocessable(f"لا يمكن تخطي الشهر {ny}/{nm:02d} لوجود مصروفات مستحقة فيه. افتحه بالترتيب.", "skip_blocked")
            gid = _create_month(conn, ny, nm, salary=0)
            for ln in E.live_lines(conn, E.month_row(conn, gid)):
                if ln["E"] is None:
                    conn.execute("INSERT INTO month_counts(month_id,denomination_id,hand_counted) VALUES(?,?,?)",
                                 (gid, ln["denomination_id"], ln["A1"]))
            _close_month(conn, user, gid, "إقفال تلقائي لشهر بلا نشاط", auto=True)
            created.append(gid)
            ny, nm = E.ym_next(ny, nm)
        mid = _create_month(conn, ty, tm)
        audit(conn, user, "month", mid, "open", after={"year": ty, "month": tm, "auto_closed": created})
    return {"month_id": mid, "auto_closed": created}


def set_prices(conn, user, month_id, prices, confirm=False):
    """V8: تغيير سعر بأكثر من النسبة المحددة عن الشهر السابق يتطلب تأكيداً."""
    with tx(conn):
        month = require_mutable_month(conn, month_id)
        prev = E.prev_month_of(conn, month)
        pct = int(get_setting(conn, "v8_pct", "10"))
        prev_prices = E.prices_by_denom(conn, prev["id"]) if prev else {}
        before = {k: v[0] for k, v in E.prices_by_denom(conn, month_id).items()}
        todo, flagged = [], []
        for k, v in (prices or {}).items():
            did = _denom(conn, k)["id"]
            if v in (None, ""):
                todo.append((did, None))
                continue
            p = as_price_x100(v)
            old = prev_prices.get(did)
            if old and abs(p - old[0]) * 100 > old[0] * pct:
                flagged.append({"denomination_id": did, "old": old[0], "new": p})
            todo.append((did, p))
        if flagged and not confirm:
            raise ApiError(409, f"تغيّر السعر بأكثر من {pct}% عن الشهر السابق: أكّد التغيير (V8)", "needs_confirm", flagged)
        for did, p in todo:
            if p is None:
                conn.execute("DELETE FROM month_prices WHERE month_id=? AND denomination_id=?", (month_id, did))
            else:
                conn.execute(
                    "INSERT INTO month_prices(month_id,denomination_id,price_x100,suggested) VALUES(?,?,?,0) "
                    "ON CONFLICT(month_id,denomination_id) DO UPDATE SET price_x100=excluded.price_x100, suggested=0",
                    (month_id, did, p),
                )
        after = {k: v[0] for k, v in E.prices_by_denom(conn, month_id).items()}
        audit(conn, user, "month_prices", month_id, "update", before, after)
    return {"ok": True, "flagged": flagged}


def set_counts(conn, user, month_id, counts):
    """المتبقي عندك (E): الجرد اليدوي. أول الشهر لا يُدخل هنا إطلاقاً (V2)."""
    with tx(conn):
        require_mutable_month(conn, month_id)
        before = E.counts_by_denom(conn, month_id)
        for k, v in (counts or {}).items():
            did = _denom(conn, k)["id"]
            if v in (None, ""):
                conn.execute("DELETE FROM month_counts WHERE month_id=? AND denomination_id=?", (month_id, did))
            else:
                conn.execute(
                    "INSERT INTO month_counts(month_id,denomination_id,hand_counted) VALUES(?,?,?) "
                    "ON CONFLICT(month_id,denomination_id) DO UPDATE SET hand_counted=excluded.hand_counted",
                    (month_id, did, as_int(v, "المتبقي عندك", 0)),
                )
        audit(conn, user, "month_counts", month_id, "update", before, E.counts_by_denom(conn, month_id))
    return {"ok": True}


def set_finance(conn, user, month_id, data):
    with tx(conn):
        require_mutable_month(conn, month_id)
        before = E.finance_row(conn, month_id)
        sal = as_int(data["mgmt_salary"], "راتب الإدارة", 0) if "mgmt_salary" in data else before["mgmt_salary"]
        oth = as_int(data["other_revenue"], "إيرادات أخرى", 0) if "other_revenue" in data else before["other_revenue"]
        note = as_text(data.get("note"), "الملاحظة") if "note" in data else before["note"]
        conn.execute(
            "INSERT INTO month_finance(month_id,mgmt_salary,other_revenue,note) VALUES(?,?,?,?) "
            "ON CONFLICT(month_id) DO UPDATE SET mgmt_salary=excluded.mgmt_salary, "
            "other_revenue=excluded.other_revenue, note=excluded.note",
            (month_id, sal, oth, note),
        )
        audit(conn, user, "month_finance", month_id, "update", before, E.finance_row(conn, month_id))
    return {"ok": True}


def set_cutoff_date(conn, user, month_id, cutoff_date):
    cutoff_date = as_date(cutoff_date, "تاريخ القطع")
    with tx(conn):
        month = require_mutable_month(conn, month_id)
        if cutoff_date < E.month_start(month):
            raise bad("تاريخ القطع يجب ألا يسبق بداية الشهر")
        for tbl, col in (
            ("print_batches", "batch_date"),
            ("card_adjustments", "adj_date"),
            ("retailer_moves", "move_date"),
            ("debt_payments", "pay_date"),
        ):
            mx = conn.execute(f"SELECT MAX({col}) m FROM {tbl} WHERE month_id=? AND voided=0", (month_id,)).fetchone()["m"]
            if mx and mx > cutoff_date:
                raise conflict(f"توجد حركات مسجلة بتاريخ {mx} بعد تاريخ القطع الجديد")
        before = month["cutoff_date"]
        conn.execute("UPDATE months SET cutoff_date=? WHERE id=?", (cutoff_date, month_id))
        audit(conn, user, "month", month_id, "cutoff_date", {"cutoff_date": before}, {"cutoff_date": cutoff_date})
    return {"ok": True, "cutoff_date": cutoff_date}


# ---------------------------------------------------------------- المطبوعات والتسويات (5.3)


def add_print(conn, user, date, denomination_id, qty, label=""):
    date = as_date(date)
    qty = as_int(qty, "الكمية", 1)
    label = as_text(label, "الوسم", maxlen=60)
    with tx(conn):
        month = require_open_month(conn)
        d = _denom(conn, denomination_id)
        warnings = check_date(month, date)
        cur = conn.execute(
            "INSERT INTO print_batches(month_id,batch_date,denomination_id,qty,label,created_by,created_at) VALUES(?,?,?,?,?,?,?)",
            (month["id"], date, d["id"], qty, label or None, _uid(user), now()),
        )
        audit(conn, user, "print_batch", cur.lastrowid, "create", after=_row(conn, "print_batches", cur.lastrowid))
    return {"id": cur.lastrowid, "warnings": warnings}


def add_adjustment(conn, user, date, denomination_id, qty, reason, note=""):
    date = as_date(date)
    qty = as_int(qty, "الكمية", 1)
    if reason not in ADJ_REASONS:
        raise bad("سبب التسوية غير صالح")
    note = as_text(note, "الملاحظة")
    with tx(conn):
        month = require_open_month(conn)
        d = _denom(conn, denomination_id)
        warnings = check_date(month, date)
        cur = conn.execute(
            "INSERT INTO card_adjustments(month_id,adj_date,denomination_id,qty,reason,note,created_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (month["id"], date, d["id"], qty, reason, note or None, _uid(user), now()),
        )
        audit(conn, user, "card_adjustment", cur.lastrowid, "create", after=_row(conn, "card_adjustments", cur.lastrowid))
    return {"id": cur.lastrowid, "warnings": warnings}


def _void_simple(conn, user, table, entity, rid, reason):
    reason = as_reason(reason)
    with tx(conn):
        row = _row(conn, table, rid)
        if not row:
            raise not_found()
        if row["voided"]:
            raise conflict("ملغاة سابقاً")
        require_mutable_month(conn, row["month_id"])
        conn.execute(f"UPDATE {table} SET voided=1, void_reason=? WHERE id=?", (reason, rid))
        audit(conn, user, entity, rid, "void", before=row, reason=reason)
    return {"ok": True}


def void_print(conn, user, rid, reason):
    return _void_simple(conn, user, "print_batches", "print_batch", rid, reason)


def void_adjustment(conn, user, rid, reason):
    return _void_simple(conn, user, "card_adjustments", "card_adjustment", rid, reason)


# ---------------------------------------------------------------- البقايل (4.3)


def create_retailer(conn, user, name, phone="", note="", quota=None):
    name = as_text(name, "اسم البقالة", required=True, maxlen=80)
    with tx(conn):
        if conn.execute("SELECT 1 FROM retailers WHERE name=?", (name,)).fetchone():
            raise conflict("اسم البقالة مستخدم")
        cur = conn.execute("INSERT INTO retailers(name,phone,note,active,is_direct) VALUES(?,?,?,1,0)",
                           (name, as_text(phone, "الهاتف", maxlen=40) or None, as_text(note, "الملاحظة") or None))
        rid = cur.lastrowid
        _set_quota(conn, rid, quota or {})
        audit(conn, user, "retailer", rid, "create", after=_row(conn, "retailers", rid))
    return {"id": rid}


def _set_quota(conn, rid, quota):
    for k, v in quota.items():
        did = _denom(conn, k)["id"]
        q = as_int(v, "الحصة", 0)
        if q == 0:
            conn.execute("DELETE FROM retailer_quota WHERE retailer_id=? AND denomination_id=?", (rid, did))
        else:
            conn.execute(
                "INSERT INTO retailer_quota(retailer_id,denomination_id,qty) VALUES(?,?,?) "
                "ON CONFLICT(retailer_id,denomination_id) DO UPDATE SET qty=excluded.qty",
                (rid, did, q),
            )


def update_retailer(conn, user, rid, data):
    with tx(conn):
        before = _row(conn, "retailers", rid)
        if not before:
            raise not_found("بقالة غير موجودة")
        name = as_text(data.get("name", before["name"]), "اسم البقالة", required=True, maxlen=80)
        if conn.execute("SELECT 1 FROM retailers WHERE name=? AND id<>?", (name, rid)).fetchone():
            raise conflict("اسم البقالة مستخدم")
        active = int(bool(data.get("active", before["active"])))
        if not active and before["active"]:
            if before["is_direct"]:
                raise conflict("لا يمكن إيقاف بقالة المبيعات المباشرة")
            for ov in E.retailers_overview(conn):
                if ov["id"] == rid and ov["total_cards"] > 0:
                    raise conflict(f"عند البقالة {ov['total_cards']} كرت: رجِّعها أو حاسبها قبل الإيقاف", "has_stock")
        phone = as_text(data.get("phone", before["phone"]), "الهاتف", maxlen=40) or None
        note = as_text(data.get("note", before["note"]), "الملاحظة") or None
        conn.execute("UPDATE retailers SET name=?, phone=?, note=?, active=? WHERE id=?", (name, phone, note, active, rid))
        if "quota" in data:
            _set_quota(conn, rid, data["quota"] or {})
        audit(conn, user, "retailer", rid, "update", before, _row(conn, "retailers", rid))
    return {"ok": True}


def _insert_move(conn, user, rid, month, date, mtype, did=None, qty=0, price=None, due=0, paid=0, group=None, note=None):
    cur = conn.execute(
        "INSERT INTO retailer_moves(retailer_id,month_id,move_date,type,denomination_id,qty,price_x100,"
        "amount_due,amount_paid,group_id,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (rid, month["id"], date, mtype, did, qty, price, due, paid, group, note or None, _uid(user), now()),
    )
    audit(conn, user, "retailer_move", cur.lastrowid, "create", after=_row(conn, "retailer_moves", cur.lastrowid))
    return cur.lastrowid


def _retailer(conn, rid, need_active=True):
    r = _row(conn, "retailers", as_int(rid, "البقالة", 1))
    if not r:
        raise not_found("بقالة غير موجودة")
    if need_active and not r["active"]:
        raise conflict("البقالة موقوفة")
    return r


def _check_stock(conn, rid, did, qty, label, what):
    have = E.retailer_stock(conn, rid, did)
    if qty > have:
        raise unprocessable(f"V4: {what} {qty} من {label} لكن الموجود عند البقالة {have} فقط", "exceeds_stock",
                            {"denomination_id": did, "have": have, "asked": qty})


def _do_deliver(conn, user, r, month, date, agg, note, group=None):
    ids = []
    for did, q in agg.items():
        ids.append(_insert_move(conn, user, r["id"], month, date, "deliver", did, q, note=note, group=group))
    return ids


def _group(conn, ids):
    if len(ids) > 1:
        g = ids[0]
        conn.execute(f"UPDATE retailer_moves SET group_id=? WHERE id IN ({','.join('?' * len(ids))})", (g, *ids))
        return g
    return None


def _do_settle(conn, user, r, month, date, agg, paid, note):
    prices = E.prices_by_denom(conn, month["id"])
    due_total, ids = 0, []
    for did, q in agg.items():
        d = _denom(conn, did)
        p = prices.get(did)
        if not p:
            raise unprocessable(f"حدد سعر الفئة {d['label']} لهذا الشهر قبل المحاسبة", "price_missing", {"denomination_id": did})
        _check_stock(conn, r["id"], did, q, d["label"], "محاسبة على")
        due = E.round_amount(q, p[0])
        due_total += due
        ids.append(_insert_move(conn, user, r["id"], month, date, "settle", did, q, price=p[0], due=due, note=note))
    paid = due_total if paid is None else as_int(paid, "المقبوض", 0)
    if paid > 0:
        ids.append(_insert_move(conn, user, r["id"], month, date, "payment", paid=paid, note=note))
    return ids, due_total, paid


def retailer_debt(conn, rid):
    r = conn.execute("SELECT COALESCE(SUM(amount_due),0)-COALESCE(SUM(amount_paid),0) d FROM retailer_moves "
                     "WHERE retailer_id=? AND voided=0", (rid,)).fetchone()
    return r["d"]


def deliver(conn, user, rid, date, items, note=""):
    date, note = as_date(date), as_text(note, "الملاحظة")
    with tx(conn):
        month = require_open_month(conn)
        r = _retailer(conn, rid)
        agg = _items(conn, items)
        if not agg:
            raise bad("أدخل كمية واحدة على الأقل")
        warnings = check_date(month, date)
        ids = _do_deliver(conn, user, r, month, date, agg, note)
        g = _group(conn, ids)
        warnings += _v15_warnings(conn, month, set(agg))
    return {"ids": ids, "group_id": g, "warnings": warnings}


def settle(conn, user, rid, date, items, paid=None, deliver_items=None, note=""):
    """واجهة المحاسبة: paid=None يعني المقبوض = المستحق كاملاً (الافتراضي في 4.3)."""
    date, note = as_date(date), as_text(note, "الملاحظة")
    with tx(conn):
        month = require_open_month(conn)
        r = _retailer(conn, rid)
        agg = _items(conn, items)
        dagg = _items(conn, deliver_items or [])
        explicit_paid = None if paid in (None, "") else as_int(paid, "المقبوض", 0)
        if not agg and not dagg and not explicit_paid:
            raise bad("لا يوجد شيء للحفظ: أدخل مباعاً أو مبلغاً أو تسليماً")
        warnings = check_date(month, date)
        ids, due, paid_v = [], 0, 0
        if agg:
            ids, due, paid_v = _do_settle(conn, user, r, month, date, agg, explicit_paid, note)
        elif explicit_paid:
            paid_v = explicit_paid
            ids.append(_insert_move(conn, user, rid, month, date, "payment", paid=paid_v, note=note))
        dids = _do_deliver(conn, user, r, month, date, dagg, note) if dagg else []
        allids = ids + dids
        g = _group(conn, allids)
        if dagg:
            warnings += _v15_warnings(conn, month, set(dagg))
        debt = retailer_debt(conn, rid)
    return {"ids": allids, "group_id": g, "due": due, "paid": paid_v, "debt": debt, "warnings": warnings}


def return_cards(conn, user, rid, date, items, note=""):
    date, note = as_date(date), as_text(note, "الملاحظة")
    with tx(conn):
        month = require_open_month(conn)
        r = _retailer(conn, rid, need_active=False)
        agg = _items(conn, items)
        if not agg:
            raise bad("أدخل كمية واحدة على الأقل")
        warnings = check_date(month, date)
        ids = []
        for did, q in agg.items():
            d = _denom(conn, did)
            _check_stock(conn, r["id"], did, q, d["label"], "ترجيع")
            ids.append(_insert_move(conn, user, rid, month, date, "return", did, q, note=note))
        _group(conn, ids)
    return {"ids": ids, "warnings": warnings}


def add_payment(conn, user, rid, date, amount, note=""):
    date, note = as_date(date), as_text(note, "الملاحظة")
    amount = as_int(amount, "المبلغ", 1)
    with tx(conn):
        month = require_open_month(conn)
        _retailer(conn, rid, need_active=False)
        warnings = check_date(month, date)
        before_debt = retailer_debt(conn, rid)
        if amount > before_debt:
            warnings.append(f"المبلغ ({amount:,}) أكبر من الدين الحالي ({before_debt:,}): الزائد يظهر رصيداً لها")
        mid = _insert_move(conn, user, rid, month, date, "payment", paid=amount, note=note)
    return {"id": mid, "debt": retailer_debt(conn, rid), "warnings": warnings}


def add_opening(conn, user, rid, date, items=None, debt=None, note=""):
    """رصيد افتتاحي للبقالة: كروت (في الشهر الأول فقط) أو دين مالي (أي وقت)."""
    date, note = as_date(date), as_text(note, "الملاحظة")
    with tx(conn):
        month = require_open_month(conn)
        _retailer(conn, rid, need_active=False)
        agg = _items(conn, items or [])
        debt = as_int(debt, "الدين الافتتاحي", 0, required=False) or 0
        if not agg and not debt:
            raise bad("أدخل كروتاً أو ديناً افتتاحياً")
        if agg and E.prev_month_of(conn, month) is not None:
            raise unprocessable("الكروت الافتتاحية تُسجَّل في الشهر الأول فقط. استخدم «تسليم» بعده.", "opening_locked")
        warnings = check_date(month, date)
        ids = [_insert_move(conn, user, rid, month, date, "opening", did, q, note=note) for did, q in agg.items()]
        if debt:
            ids.append(_insert_move(conn, user, rid, month, date, "opening", None, 0, due=debt, note=note))
    return {"ids": ids, "warnings": warnings}


def direct_sale(conn, user, date, items, paid=None, note=""):
    """البيع المباشر (افتراض 7): تسليم ثم محاسبة فورية على بقالة «المبيعات المباشرة» في عملية واحدة."""
    date, note = as_date(date), as_text(note, "الملاحظة")
    with tx(conn):
        month = require_open_month(conn)
        r = conn.execute("SELECT * FROM retailers WHERE is_direct=1").fetchone()
        if not r:
            raise not_found("بقالة المبيعات المباشرة غير موجودة")
        r = dict(r)
        agg = _items(conn, items)
        if not agg:
            raise bad("أدخل كمية واحدة على الأقل")
        warnings = check_date(month, date)
        ids = _do_deliver(conn, user, r, month, date, agg, note)
        sids, due, paid_v = _do_settle(conn, user, r, month, date, agg,
                                       None if paid in (None, "") else as_int(paid, "المقبوض", 0), note)
        allids = ids + sids
        g = _group(conn, allids)
        warnings += _v15_warnings(conn, month, set(agg))
    return {"ids": allids, "group_id": g, "due": due, "paid": paid_v, "warnings": warnings}


def void_move(conn, user, move_id, reason):
    """V11 + V10: الإلغاء بدل الحذف بسبب، وحركات شهر مقفل لا تُلغى. تُلغى المجموعة كلها معاً."""
    reason = as_reason(reason)
    with tx(conn):
        mv = _row(conn, "retailer_moves", move_id)
        if not mv:
            raise not_found()
        if mv["voided"]:
            raise conflict("ملغاة سابقاً")
        require_mutable_month(conn, mv["month_id"])
        if mv["group_id"]:
            rows = [dict(r) for r in conn.execute(
                "SELECT * FROM retailer_moves WHERE group_id=? AND voided=0", (mv["group_id"],))]
        else:
            rows = [mv]
        for row in rows:
            require_mutable_month(conn, row["month_id"])
            conn.execute("UPDATE retailer_moves SET voided=1, void_reason=? WHERE id=?", (reason, row["id"]))
            audit(conn, user, "retailer_move", row["id"], "void", before=row, reason=reason)
        for did in {row["denomination_id"] for row in rows if row["denomination_id"]}:
            left = E.retailer_stock(conn, mv["retailer_id"], did)
            if left < 0:
                d = _denom(conn, did)
                raise unprocessable(
                    f"لا يمكن الإلغاء: يترك رصيد {d['label']} عند البقالة سالباً ({left}). ألغِ الحركات اللاحقة أولاً.",
                    "negative_stock")
    return {"ok": True, "voided": [r["id"] for r in rows]}


# ---------------------------------------------------------------- المصروفات (5.4)


def _expense_due(conn, paid_date, due_year, due_month, month):
    if due_year in (None, "") or due_month in (None, ""):
        y, m = int(paid_date[:4]), int(paid_date[5:7])
    else:
        y, m = as_int(due_year, "سنة الاستحقاق", 2000, 2200), as_int(due_month, "شهر الاستحقاق", 1, 12)
    warnings = []
    if E.ym_index(y, m) < E.ym_index(month["year"], month["month"]):
        warnings.append(f"شهر الاستحقاق {y}/{m:02d} مقفل (V10): سُجِّل المصروف في الشهر المفتوح {month['year']}/{month['month']:02d}")
        y, m = month["year"], month["month"]
    elif E.ym_index(y, m) > E.ym_index(month["year"], month["month"]):
        warnings.append(f"دفعة مقدّمة: المصروف مستحق في {y}/{m:02d} وسيُخصم من ربح ذلك الشهر")
    return y, m, warnings


def _category(conn, cid):
    c = _row(conn, "expense_categories", as_int(cid, "التصنيف", 1))
    if not c or not c["active"]:
        raise bad("تصنيف غير موجود أو موقوف")
    return c


def _dup_warning(conn, y, m, cid, amount, exclude=None):
    q = "SELECT COUNT(*) c FROM expenses WHERE due_year=? AND due_month=? AND category_id=? AND amount=? AND voided=0"
    args = [y, m, cid, amount]
    if exclude:
        q += " AND id<>?"
        args.append(exclude)
    if conn.execute(q, args).fetchone()["c"]:
        return ["V9: يوجد مصروف بنفس التصنيف ونفس المبلغ في هذا الشهر: تأكد أنه ليس مكرراً"]
    return []


def add_expense(conn, user, paid_date, category_id, description, amount, payee="", note="", due_year=None, due_month=None):
    paid_date = as_date(paid_date, "تاريخ الدفع")
    amount = as_int(amount, "المبلغ", 1)
    description = as_text(description, "البيان", required=True, maxlen=200)
    with tx(conn):
        month = require_open_month(conn)
        c = _category(conn, category_id)
        y, m, warnings = _expense_due(conn, paid_date, due_year, due_month, month)
        warnings += _dup_warning(conn, y, m, c["id"], amount)
        cur = conn.execute(
            "INSERT INTO expenses(paid_date,due_year,due_month,category_id,description,amount,payee,note,created_by,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (paid_date, y, m, c["id"], description, amount, as_text(payee, "المستفيد", maxlen=100) or None,
             as_text(note, "الملاحظة") or None, _uid(user), now()),
        )
        audit(conn, user, "expense", cur.lastrowid, "create", after=_row(conn, "expenses", cur.lastrowid))
    return {"id": cur.lastrowid, "warnings": warnings}


def _expense_editable(conn, row):
    mo = E.month_by_ym(conn, row["due_year"], row["due_month"])
    if mo and mo["status"] == "closed":
        raise conflict("المصروف يخص شهراً مقفلاً ولا يُعدَّل (V10)", "month_closed")


def update_expense(conn, user, eid, data):
    with tx(conn):
        before = _row(conn, "expenses", eid)
        if not before:
            raise not_found()
        if before["voided"]:
            raise conflict("المصروف ملغى")
        _expense_editable(conn, before)
        month = require_open_month(conn)
        paid_date = as_date(data.get("paid_date", before["paid_date"]), "تاريخ الدفع")
        amount = as_int(data.get("amount", before["amount"]), "المبلغ", 1)
        desc = as_text(data.get("description", before["description"]), "البيان", required=True, maxlen=200)
        cid = _category(conn, data.get("category_id", before["category_id"]))["id"]
        y, m, warnings = _expense_due(conn, paid_date, data.get("due_year", before["due_year"]),
                                      data.get("due_month", before["due_month"]), month)
        warnings += _dup_warning(conn, y, m, cid, amount, exclude=eid)
        conn.execute(
            "UPDATE expenses SET paid_date=?, due_year=?, due_month=?, category_id=?, description=?, amount=?, payee=?, note=? WHERE id=?",
            (paid_date, y, m, cid, desc, amount,
             as_text(data.get("payee", before["payee"]), "المستفيد", maxlen=100) or None,
             as_text(data.get("note", before["note"]), "الملاحظة") or None, eid),
        )
        audit(conn, user, "expense", eid, "update", before, _row(conn, "expenses", eid))
    return {"ok": True, "warnings": warnings}


def void_expense(conn, user, eid, reason):
    reason = as_reason(reason)
    with tx(conn):
        row = _row(conn, "expenses", eid)
        if not row:
            raise not_found()
        if row["voided"]:
            raise conflict("ملغى سابقاً")
        _expense_editable(conn, row)
        conn.execute("UPDATE expenses SET voided=1, void_reason=? WHERE id=?", (reason, eid))
        audit(conn, user, "expense", eid, "void", before=row, reason=reason)
    return {"ok": True}


def save_category(conn, user, cid, name, active=True):
    name = as_text(name, "الاسم", required=True, maxlen=80)
    with tx(conn):
        if cid is None:
            if conn.execute("SELECT 1 FROM expense_categories WHERE name=?", (name,)).fetchone():
                raise conflict("التصنيف موجود")
            cur = conn.execute("INSERT INTO expense_categories(name,active) VALUES(?,1)", (name,))
            audit(conn, user, "expense_category", cur.lastrowid, "create", after={"name": name})
            return {"id": cur.lastrowid}
        before = _row(conn, "expense_categories", cid)
        if not before:
            raise not_found()
        if conn.execute("SELECT 1 FROM expense_categories WHERE name=? AND id<>?", (name, cid)).fetchone():
            raise conflict("التصنيف موجود")
        conn.execute("UPDATE expense_categories SET name=?, active=? WHERE id=?", (name, int(bool(active)), cid))
        audit(conn, user, "expense_category", cid, "update", before, _row(conn, "expense_categories", cid))
    return {"id": cid}


# ---------------------------------------------------------------- الإقفال وإعادة الفتح (القسم 7)


def close_month(conn, user, month_id, note=None):
    with tx(conn):
        return _close_month(conn, user, month_id, note)


def _close_month(conn, user, month_id, note, auto=False):
    month = E.month_row(conn, month_id)
    if not month:
        raise not_found("الشهر غير موجود")
    if month["status"] != "open":
        raise conflict("الشهر مقفل سابقاً", "month_closed")
    prev = E.prev_month_of(conn, month)
    if prev and prev["status"] != "closed":
        raise conflict("أقفل الشهر السابق أولاً (V3)", "previous_not_closed")
    sheet = E.month_sheet(conn, month_id)
    if sheet["blockers"]:
        raise unprocessable("لا يمكن إقفال الشهر: صحّح الأخطاء الحمراء أولاً", "close_blocked", sheet["blockers"])
    note = (note or "").strip()
    reds = [a for a in sheet["alerts"] if a["level"] == "red"]
    if reds and not note:
        raise unprocessable("توجد تنبيهات حمراء (فرق جرد أو تطابق مبيعات): اكتب سبباً للإقفال معها (V5/V6)",
                            "note_required", reds)
    for ln in sheet["lines"]:
        conn.execute(
            "INSERT INTO month_close_lines(month_id,denomination_id,open_hand,open_ret,printed,adj,hand_close,ret_close,"
            "sold,settled,variance,price_x100,amount) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (month_id, ln["denomination_id"], ln["A1"], ln["A2"], ln["B"], ln["C"], ln["E"], ln["F"], ln["H"],
             ln["settled"], ln["variance"], ln["P"], ln["M"] or 0),
        )
    inc = sheet["income"]
    conn.execute(
        "INSERT INTO month_close_summary(month_id,revenue,other_revenue,expenses_total,mgmt_salary,debt_payment,carry_in,"
        "distributable,share_each,carry_out,partners_n) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (month_id, inc["sales"], inc["other_revenue"], inc["expenses_total"], inc["mgmt_salary"], inc["debt_payment"],
         inc["carry_in"], inc["distributable"], inc["share_each"], inc["carry_out"], inc["partners_n"]),
    )
    if inc["share_each"] > 0:
        for p in conn.execute("SELECT id FROM partners WHERE active=1"):
            conn.execute(
                "INSERT INTO partner_entries(partner_id,month_id,entry_date,type,amount,note,created_by,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (p["id"], month_id, month["cutoff_date"], "distribution", inc["share_each"],
                 f"توزيع أرباح {month['year']}/{month['month']:02d}", _uid(user), now()),
            )
    conn.execute(
        "UPDATE months SET status='closed', closed_at=?, closed_by=?, close_note=?, auto_closed=? WHERE id=?",
        (now(), _uid(user), note or None, int(auto), month_id),
    )
    audit(conn, user, "month", month_id, "close", after={"summary": inc, "totals": sheet["totals"]}, reason=note or None)
    return {"month_id": month_id, "income": inc, "alerts": sheet["alerts"]}


def _pristine(conn, month):
    mid = month["id"]
    for t in ("print_batches", "card_adjustments", "retailer_moves", "debt_payments", "partner_entries"):
        if conn.execute(f"SELECT 1 FROM {t} WHERE month_id=? LIMIT 1", (mid,)).fetchone():
            return False
    if conn.execute("SELECT 1 FROM month_counts WHERE month_id=? LIMIT 1", (mid,)).fetchone():
        return False
    f = E.finance_row(conn, mid)
    return f["other_revenue"] == 0 and not f["note"]


def reopen_month(conn, user, month_id, reason):
    """للمدير فقط (يُفرض في الخادم). لآخر شهر مقفل، وبشرط أن يكون اللاحق (إن وُجد) فارغاً."""
    reason = as_reason(reason)
    with tx(conn):
        month = E.month_row(conn, month_id)
        if not month:
            raise not_found("الشهر غير موجود")
        if month["status"] != "closed":
            raise conflict("الشهر مفتوح أصلاً")
        nxt = E.month_by_ym(conn, *E.ym_next(month["year"], month["month"]))
        if nxt:
            if nxt["status"] != "open" or not _pristine(conn, nxt):
                raise conflict("لا يمكن إعادة فتح شهر بعده شهر عليه عمل: أعد فتح الأحدث أولاً", "has_later_month")
            for t in ("month_prices", "month_finance", "month_counts"):
                conn.execute(f"DELETE FROM {t} WHERE month_id=?", (nxt["id"],))
            conn.execute("DELETE FROM months WHERE id=?", (nxt["id"],))
            audit(conn, user, "month", nxt["id"], "discard_empty", before=nxt, reason=f"إعادة فتح الشهر السابق: {reason}")
        snap = {
            "lines": [dict(r) for r in conn.execute("SELECT * FROM month_close_lines WHERE month_id=?", (month_id,))],
            "summary": dict(conn.execute("SELECT * FROM month_close_summary WHERE month_id=?", (month_id,)).fetchone()),
        }
        conn.execute("DELETE FROM month_close_lines WHERE month_id=?", (month_id,))
        conn.execute("DELETE FROM month_close_summary WHERE month_id=?", (month_id,))
        conn.execute("UPDATE partner_entries SET voided=1, void_reason=? WHERE month_id=? AND type='distribution' AND voided=0",
                     (f"إعادة فتح الشهر: {reason}", month_id))
        conn.execute("UPDATE months SET status='open', closed_at=NULL, closed_by=NULL, close_note=NULL, auto_closed=0 WHERE id=?",
                     (month_id,))
        audit(conn, user, "month", month_id, "reopen", before=snap, reason=reason)
    return {"ok": True}


# ---------------------------------------------------------------- الديون والشركاء (5.6)


def add_debt(conn, user, creditor, amount, opened_date, note=""):
    creditor = as_text(creditor, "الدائن", required=True, maxlen=100)
    amount, opened_date = as_int(amount, "المبلغ", 1), as_date(opened_date, "التاريخ")
    with tx(conn):
        cur = conn.execute("INSERT INTO debts(creditor,original_amount,opened_date,note,status) VALUES(?,?,?,?,'open')",
                           (creditor, amount, opened_date, as_text(note, "الملاحظة") or None))
        audit(conn, user, "debt", cur.lastrowid, "create", after=_row(conn, "debts", cur.lastrowid))
    return {"id": cur.lastrowid}


def debt_remaining(conn, did):
    d = _row(conn, "debts", did)
    paid = conn.execute("SELECT COALESCE(SUM(amount),0) s FROM debt_payments WHERE debt_id=? AND voided=0", (did,)).fetchone()["s"]
    return d["original_amount"] - paid


def pay_debt(conn, user, did, date, amount, note=""):
    date, amount = as_date(date), as_int(amount, "المبلغ", 1)
    with tx(conn):
        month = require_open_month(conn)
        d = _row(conn, "debts", did)
        if not d:
            raise not_found("دين غير موجود")
        if d["status"] != "open":
            raise conflict("الدين غير مفتوح")
        warnings = check_date(month, date)
        rem = debt_remaining(conn, did)
        if amount > rem:
            raise unprocessable(f"المبلغ أكبر من المتبقي من الدين ({rem:,})", "exceeds_debt")
        cur = conn.execute("INSERT INTO debt_payments(debt_id,pay_date,amount,month_id,note,created_by,created_at) VALUES(?,?,?,?,?,?,?)",
                           (did, date, amount, month["id"], as_text(note, "الملاحظة") or None, _uid(user), now()))
        if amount == rem:
            conn.execute("UPDATE debts SET status='settled' WHERE id=?", (did,))
        audit(conn, user, "debt_payment", cur.lastrowid, "create", after=_row(conn, "debt_payments", cur.lastrowid))
    return {"id": cur.lastrowid, "remaining": rem - amount, "warnings": warnings}


def void_debt_payment(conn, user, pid, reason):
    reason = as_reason(reason)
    with tx(conn):
        row = _row(conn, "debt_payments", pid)
        if not row:
            raise not_found()
        if row["voided"]:
            raise conflict("ملغاة سابقاً")
        require_mutable_month(conn, row["month_id"])
        conn.execute("UPDATE debt_payments SET voided=1, void_reason=? WHERE id=?", (reason, pid))
        if debt_remaining(conn, row["debt_id"]) > 0:
            conn.execute("UPDATE debts SET status='open' WHERE id=? AND status='settled'", (row["debt_id"],))
        audit(conn, user, "debt_payment", pid, "void", before=row, reason=reason)
    return {"ok": True}


def set_debt_status(conn, user, did, status, reason):
    """حسم دين قديم (سُدِّد قبل النظام أو أُسقط) دون أثر على أرباح أي شهر."""
    reason = as_reason(reason)
    if status not in ("open", "settled", "written_off"):
        raise bad("حالة غير صالحة")
    with tx(conn):
        before = _row(conn, "debts", did)
        if not before:
            raise not_found("دين غير موجود")
        conn.execute("UPDATE debts SET status=? WHERE id=?", (status, did))
        audit(conn, user, "debt", did, "status", before, _row(conn, "debts", did), reason)
    return {"ok": True}


def _rebalance_partners(conn):
    n = conn.execute("SELECT COUNT(*) c FROM partners WHERE active=1").fetchone()["c"]
    pct = round(100 / n, 2) if n else 0
    conn.execute("UPDATE partners SET share_pct=CASE WHEN active=1 THEN ? ELSE 0 END", (pct,))


def save_partner(conn, user, pid, name, active=True):
    name = as_text(name, "الاسم", required=True, maxlen=80)
    with tx(conn):
        if pid is None:
            cur = conn.execute("INSERT INTO partners(name,share_pct,active) VALUES(?,0,1)", (name,))
            pid = cur.lastrowid
            audit(conn, user, "partner", pid, "create", after={"name": name})
        else:
            before = _row(conn, "partners", pid)
            if not before:
                raise not_found()
            conn.execute("UPDATE partners SET name=?, active=? WHERE id=?", (name, int(bool(active)), pid))
            audit(conn, user, "partner", pid, "update", before, _row(conn, "partners", pid))
        _rebalance_partners(conn)
    return {"id": pid}


def add_partner_entry(conn, user, pid, date, etype, amount, note=""):
    date, amount = as_date(date), as_int(amount, "المبلغ", 1)
    if etype not in PARTNER_TYPES:
        raise bad("نوع القيد غير صالح")
    with tx(conn):
        month = require_open_month(conn)
        if not _row(conn, "partners", pid):
            raise not_found("شريك غير موجود")
        warnings = check_date(month, date)
        cur = conn.execute(
            "INSERT INTO partner_entries(partner_id,month_id,entry_date,type,amount,note,created_by,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (pid, month["id"], date, etype, amount, as_text(note, "الملاحظة") or None, _uid(user), now()))
        audit(conn, user, "partner_entry", cur.lastrowid, "create", after=_row(conn, "partner_entries", cur.lastrowid))
    return {"id": cur.lastrowid, "warnings": warnings}


def void_partner_entry(conn, user, eid, reason):
    reason = as_reason(reason)
    with tx(conn):
        row = _row(conn, "partner_entries", eid)
        if not row:
            raise not_found()
        if row["voided"]:
            raise conflict("ملغى سابقاً")
        if row["type"] == "distribution":
            raise conflict("قيود التوزيع آلية وتُلغى بإعادة فتح الشهر فقط")
        require_mutable_month(conn, row["month_id"])
        conn.execute("UPDATE partner_entries SET voided=1, void_reason=? WHERE id=?", (reason, eid))
        audit(conn, user, "partner_entry", eid, "void", before=row, reason=reason)
    return {"ok": True}


# ---------------------------------------------------------------- الفئات والإعدادات والمستخدمون


def save_denomination(conn, user, did, value=None, label=None, active=None, sort=None):
    with tx(conn):
        if did is None:
            value = as_int(value, "القيمة", 1)
            label = as_text(label or f"أبو{value}", "الاسم", required=True, maxlen=40)
            if conn.execute("SELECT 1 FROM denominations WHERE value_yer=?", (value,)).fetchone():
                raise conflict("الفئة موجودة")
            mx = conn.execute("SELECT COALESCE(MAX(sort),0) m FROM denominations").fetchone()["m"]
            cur = conn.execute("INSERT INTO denominations(value_yer,label,active,sort) VALUES(?,?,1,?)", (value, label, mx + 1))
            audit(conn, user, "denomination", cur.lastrowid, "create", after=_row(conn, "denominations", cur.lastrowid))
            return {"id": cur.lastrowid}
        before = _row(conn, "denominations", did)
        if not before:
            raise not_found()
        conn.execute(
            "UPDATE denominations SET label=?, active=?, sort=? WHERE id=?",
            (as_text(label if label is not None else before["label"], "الاسم", required=True, maxlen=40),
             int(bool(before["active"] if active is None else active)),
             before["sort"] if sort is None else as_int(sort, "الترتيب", 0), did),
        )
        audit(conn, user, "denomination", did, "update", before, _row(conn, "denominations", did))
    return {"id": did}


_SETTING_RULES = {
    "carry_deficit": lambda v: "1" if str(v) in ("1", "true", "True") else "0",
    "default_mgmt_salary": lambda v: str(as_int(v, "راتب الإدارة المبدئي", 0)),
    "v7_pct": lambda v: str(as_int(v, "نسبة V7", 1, 1000)),
    "v8_pct": lambda v: str(as_int(v, "نسبة V8", 1, 1000)),
    "stale_days": lambda v: str(as_int(v, "أيام عدم المحاسبة", 1, 3650)),
    "backup_keep_days": lambda v: str(as_int(v, "مدة حفظ النسخ", 1, 3650)),
    "network_name": lambda v: as_text(v, "اسم الشبكة", required=True, maxlen=80),
}


def update_settings(conn, user, data):
    with tx(conn):
        before = {k: get_setting(conn, k) for k in _SETTING_RULES}
        for k, v in data.items():
            if k not in _SETTING_RULES:
                raise bad(f"إعداد غير معروف: {k}")
            set_setting(conn, k, _SETTING_RULES[k](v))
        audit(conn, user, "settings", None, "update", before, {k: get_setting(conn, k) for k in _SETTING_RULES})
    return {"ok": True}


def create_user(conn, user, username, name, role, password):
    with tx(conn):
        if conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            raise conflict("اسم المستخدم مستخدم")
        uid = auth.create_user(conn, username, name, role, password, must_change=True)
        audit(conn, user, "user", uid, "create", after={"username": username, "role": role})
    return {"id": uid}


def update_user(conn, user, uid, data):
    with tx(conn):
        before = _row(conn, "users", uid)
        if not before:
            raise not_found()
        role = data.get("role", before["role"])
        active = int(bool(data.get("active", before["active"])))
        if role not in ("admin", "viewer"):
            raise bad("الدور غير صالح")
        if before["role"] == "admin" and (role != "admin" or not active):
            others = conn.execute("SELECT COUNT(*) c FROM users WHERE role='admin' AND active=1 AND id<>?", (uid,)).fetchone()["c"]
            if not others:
                raise conflict("لا يمكن إزالة آخر مدير نشط")
        conn.execute("UPDATE users SET name=?, role=?, active=? WHERE id=?",
                     (as_text(data.get("name", before["name"]), "الاسم", required=True, maxlen=80), role, active, uid))
        if "password" in data and data["password"]:
            auth.set_password(conn, uid, data["password"], must_change=True)
        if not active or "password" in data:
            auth.destroy_user_sessions(conn, uid)
        audit(conn, user, "user", uid, "update", {k: before[k] for k in ("name", "role", "active")},
              {"role": role, "active": active, "password_reset": bool(data.get("password"))})
    return {"ok": True}


def change_own_password(conn, user, old, new):
    with tx(conn):
        if not auth.authenticate(conn, user["username"], old):
            raise ApiError(403, "كلمة المرور الحالية غير صحيحة", "bad_password")
        auth.set_password(conn, user["id"], new, must_change=False)
        audit(conn, user, "user", user["id"], "password_change")
    return {"ok": True}
