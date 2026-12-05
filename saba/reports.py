"""التقارير (5.5 و5.7) وتصدير CSV. كلها قراءة فقط، والأشهر المقفلة تُقرأ من لقطتها."""
import csv
import datetime
import io

from . import engine as E
from .db import get_setting

MONTH_NAMES = ["", "يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


def month_label(m):
    return f"{MONTH_NAMES[m['month']]} {m['year']}"


# ---------------------------------------------------------------- جدول الأشهر


def _month_numbers(conn, month, today=None):
    sh = E.month_sheet(conn, month["id"], today)
    inc, t = sh["income"], sh["totals"]
    return {
        "id": month["id"], "year": month["year"], "month": month["month"], "label": month_label(month),
        "status": month["status"], "auto_closed": bool(month.get("auto_closed")),
        "printed": t["B"], "sold": t["H"], "revenue": inc["sales"], "other_revenue": inc["other_revenue"],
        "expenses": inc["expenses_total"], "mgmt_salary": inc["mgmt_salary"], "debt_payment": inc["debt_payment"],
        "carry_in": inc["carry_in"], "distributable": inc["distributable"], "share_each": inc["share_each"],
        "carry_out": inc["carry_out"], "hand": t["E"], "retailers": t["F"], "variance": t["variance"],
        "alerts_red": sum(1 for a in sh["alerts"] if a["level"] in ("red", "block")),
        "alerts_yellow": sum(1 for a in sh["alerts"] if a["level"] == "yellow"),
        "close_note": month.get("close_note"),
    }


def months_table(conn, today=None):
    return [_month_numbers(conn, m, today) for m in E.list_months(conn)]


# ---------------------------------------------------------------- اللوحة (5.5)


def dashboard(conn, today=None):
    months = E.list_months(conn)
    if not months:
        return {"setup_required": True}
    cur = E.open_month(conn) or months[-1]
    rows = months_table(conn, today)
    by_id = {r["id"]: r for r in rows}
    now_row = by_id[cur["id"]]
    prev = E.prev_month_of(conn, cur)
    prev_row = by_id.get(prev["id"]) if prev else None
    sh = E.month_sheet(conn, cur["id"], today)
    ov = E.retailers_overview(conn, today=today)
    return {
        "setup_required": False,
        "month": {"id": cur["id"], "label": month_label(cur), "status": cur["status"]},
        "has_open_month": cur["status"] == "open",
        "cards": {
            "printed": now_row["printed"], "sold": now_row["sold"], "revenue": now_row["revenue"],
            "hand": now_row["hand"] if sh["closed"] or not any(a["code"] == "COUNT" for a in sh["alerts"]) else None,
            "retailers_cards": now_row["retailers"], "expenses": now_row["expenses"],
            "mgmt_salary": now_row["mgmt_salary"], "distributable": now_row["distributable"],
            "share_each": now_row["share_each"], "retailers_debt": sum(r["debt"] for r in ov),
            "alerts_red": now_row["alerts_red"], "alerts_yellow": now_row["alerts_yellow"],
        },
        "previous": ({k: prev_row[k] for k in ("label", "printed", "sold", "revenue", "expenses", "distributable")}
                     if prev_row else None),
        "series": [{"label": r["label"], "revenue": r["revenue"], "expenses": r["expenses"]} for r in rows[-6:]],
        "steps": sh["steps"],
        "stale_retailers": [{"id": r["id"], "name": r["name"], "days": r["days_since"], "cards": r["total_cards"]}
                            for r in ov if r["stale"]],
    }


# ---------------------------------------------------------------- تحليلات


def denomination_analysis(conn):
    denoms = [d for d in E.denominations(conn)]
    months = E.list_months(conn)
    cells = {}
    for m in months:
        for ln in E.month_sheet(conn, m["id"])["lines"]:
            cells[(m["id"], ln["denomination_id"])] = (ln["H"], ln["M"])
    used = [d for d in denoms if any((m["id"], d["id"]) in cells and cells[(m["id"], d["id"])][0] for m in months)]
    return {
        "denominations": [{"id": d["id"], "label": d["label"]} for d in used],
        "months": [{"id": m["id"], "label": month_label(m), "status": m["status"]} for m in months],
        "cells": [{"month_id": mid, "denomination_id": did, "sold": s, "amount": a}
                  for (mid, did), (s, a) in cells.items() if did in {d["id"] for d in used}],
    }


def retailer_aging(conn, today=None):
    rows = [r for r in E.retailers_overview(conn, today=today) if r["total_cards"] or r["debt"]]
    rows.sort(key=lambda r: (-(r["days_since"] if r["days_since"] is not None else -1), -r["debt"]))
    return rows


def expenses_report(conn, year=None, month=None):
    cats = [dict(r) for r in conn.execute("SELECT * FROM expense_categories ORDER BY id")]
    months = E.list_months(conn)
    cur = E.open_month(conn) or (months[-1] if months else None)
    if year is None and cur:
        year, month = cur["year"], cur["month"]
    if year is None or month is None:
        today = datetime.date.today()
        year, month = today.year, today.month
    rows = [dict(r) for r in conn.execute(
        "SELECT e.*, c.name AS category FROM expenses e JOIN expense_categories c ON c.id=e.category_id "
        "WHERE e.due_year=? AND e.due_month=? ORDER BY e.paid_date DESC, e.id DESC", (year, month))]
    by_cat = {}
    for r in rows:
        if not r["voided"]:
            by_cat[r["category_id"]] = by_cat.get(r["category_id"], 0) + r["amount"]
    # متوسط آخر 3 أشهر (قبل الشهر المعروض) لكل تصنيف
    idx = E.ym_index(year, month) if year else 0
    avg = {}
    for c in cats:
        vals = []
        y, m = year, month
        for _ in range(3):
            y, m = E.ym_prev(y, m)
            vals.append(conn.execute(
                "SELECT COALESCE(SUM(amount),0) s FROM expenses WHERE category_id=? AND due_year=? AND due_month=? AND voided=0",
                (c["id"], y, m)).fetchone()["s"])
        avg[c["id"]] = round(sum(vals) / 3) if idx else 0
    matrix = []
    for r in conn.execute(
        "SELECT due_year y, due_month m, category_id c, SUM(amount) s FROM expenses WHERE voided=0 GROUP BY 1,2,3 ORDER BY 1,2"):
        matrix.append({"year": r["y"], "month": r["m"], "category_id": r["c"], "amount": r["s"]})
    return {
        "year": year, "month": month, "rows": rows, "categories": cats,
        "by_category": [{"category_id": c["id"], "name": c["name"], "amount": by_cat.get(c["id"], 0), "avg3": avg[c["id"]]}
                        for c in cats if c["active"] or by_cat.get(c["id"])],
        "total": sum(by_cat.values()), "matrix": matrix,
    }


def partners_summary(conn):
    out = []
    for p in conn.execute("SELECT * FROM partners ORDER BY id"):
        tot = {r["type"]: r["s"] for r in conn.execute(
            "SELECT type, SUM(amount) s FROM partner_entries WHERE partner_id=? AND voided=0 GROUP BY 1", (p["id"],))}
        entries = [dict(r) for r in conn.execute(
            "SELECT * FROM partner_entries WHERE partner_id=? ORDER BY entry_date DESC, id DESC LIMIT 200", (p["id"],))]
        out.append({"id": p["id"], "name": p["name"], "active": bool(p["active"]), "share_pct": p["share_pct"],
                    "cash_in": tot.get("cash_in", 0), "work_in": tot.get("work_in", 0),
                    "withdrawal": tot.get("withdrawal", 0), "distribution": tot.get("distribution", 0),
                    "balance": tot.get("distribution", 0) - tot.get("withdrawal", 0), "entries": entries})
    return out


def debts_summary(conn):
    out = []
    for d in conn.execute("SELECT * FROM debts ORDER BY status='open' DESC, opened_date DESC, id DESC"):
        pays = [dict(r) for r in conn.execute("SELECT * FROM debt_payments WHERE debt_id=? ORDER BY pay_date, id", (d["id"],))]
        paid = sum(p["amount"] for p in pays if not p["voided"])
        out.append({**dict(d), "paid": paid, "remaining": d["original_amount"] - paid, "payments": pays})
    return out


def month_report(conn, month_id, today=None):
    """بيانات ملخص الشهر القابل للطباعة (5.7): ورقة الشهر + المصروفات + الحركات."""
    sh = E.month_sheet(conn, month_id, today)
    if not sh:
        return None
    m = sh["month"]
    exp = [dict(r) for r in conn.execute(
        "SELECT e.paid_date, e.description, e.amount, c.name category, e.payee FROM expenses e "
        "JOIN expense_categories c ON c.id=e.category_id WHERE e.due_year=? AND e.due_month=? AND e.voided=0 "
        "ORDER BY c.id, e.paid_date", (m["year"], m["month"]))]
    by_cat = {}
    for r in exp:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + r["amount"]
    return {"sheet": sh, "label": month_label(m), "network": get_setting(conn, "network_name", ""),
            "expenses": exp, "expenses_by_category": by_cat,
            "close_note": m.get("close_note"), "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}


def month_activity(conn, month_id):
    prints = [dict(r) for r in conn.execute(
        "SELECT p.*, d.label AS denom_label FROM print_batches p JOIN denominations d ON d.id=p.denomination_id "
        "WHERE p.month_id=? ORDER BY p.batch_date DESC, p.id DESC", (month_id,))]
    adjs = [dict(r) for r in conn.execute(
        "SELECT a.*, d.label AS denom_label FROM card_adjustments a JOIN denominations d ON d.id=a.denomination_id "
        "WHERE a.month_id=? ORDER BY a.adj_date DESC, a.id DESC", (month_id,))]
    return {"prints": prints, "adjustments": adjs}


def retailer_detail(conn, rid, today=None):
    ov = next((r for r in E.retailers_overview(conn, today=today) if r["id"] == rid), None)
    if not ov:
        return None
    moves = [dict(r) for r in conn.execute(
        "SELECT m.*, d.label FROM retailer_moves m LEFT JOIN denominations d ON d.id=m.denomination_id "
        "WHERE m.retailer_id=? ORDER BY m.move_date DESC, m.id DESC LIMIT 500", (rid,))]
    closed = {m["id"] for m in E.list_months(conn) if m["status"] == "closed"}
    for mv in moves:
        mv["locked"] = mv["month_id"] in closed
    return {"retailer": ov, "moves": moves}


# ---------------------------------------------------------------- CSV


def _cell(v):
    """يمنع حقن الصيغ في Excel: النص الذي يبدأ بـ = + - @ يُسبق بفاصلة عليا."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def csv_bytes(headers, rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow([_cell(h) for h in headers])
    for r in rows:
        w.writerow([_cell(c) for c in r])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def export_months(conn, today=None):
    rows = months_table(conn, today)
    return csv_bytes(
        ["الشهر", "الحالة", "المطبوع", "المباع", "المبيعات", "إيرادات أخرى", "المخروج", "راتب الإدارة", "سداد ديون",
         "مُرحَّل من قبل", "القابل للتوزيع", "حصة الشريك", "مُرحَّل لبعد"],
        [[r["label"], "مقفل" if r["status"] == "closed" else "مفتوح", r["printed"], r["sold"], r["revenue"],
          r["other_revenue"], r["expenses"], r["mgmt_salary"], r["debt_payment"], r["carry_in"], r["distributable"],
          r["share_each"], r["carry_out"]] for r in rows])


def export_month_sheet(conn, month_id, today=None):
    sh = E.month_sheet(conn, month_id, today)
    if not sh:
        return None
    head = ["الفئة", "عندي أول الشهر", "عند البقايل أول الشهر", "متبقي الشهر السابق", "المطبوع", "تسويات", "المتاح",
            "متبقي عندي", "متبقي عند البقايل", "إجمالي المتبقي", "المباع", "السعر", "المبلغ", "فرق الجرد"]
    rows = [[ln["label"], ln["A1"], ln["A2"], ln["A"], ln["B"], ln["C"], ln["D"], ln["E"], ln["F"], ln["G"], ln["H"],
             E.price_str(ln["P"]), ln["M"], ln["variance"]] for ln in sh["lines"]]
    t = sh["totals"]
    rows.append(["الإجمالي", t["A1"], t["A2"], t["A"], t["B"], t["C"], t["D"], t["E"], t["F"], t["G"], t["H"], "", t["M"], t["variance"]])
    inc = sh["income"]
    rows += [[], ["قائمة الدخل"], ["مبيعات الكروت", inc["sales"]], ["إيرادات أخرى", inc["other_revenue"]],
             ["المخروج", inc["expenses_total"]], ["الربح قبل راتب الإدارة", inc["profit_before_salary"]],
             ["راتب الإدارة", inc["mgmt_salary"]], ["سداد ديون الشبكة", inc["debt_payment"]],
             ["المُرحَّل من السابق", inc["carry_in"]], ["القابل للتوزيع", inc["distributable"]],
             ["حصة كل شريك", inc["share_each"]], ["المُرحَّل للشهر التالي", inc["carry_out"]]]
    return csv_bytes(head, rows)


def export_expenses(conn, year=None, month=None):
    rep = expenses_report(conn, year, month)
    return csv_bytes(["تاريخ الدفع", "شهر الاستحقاق", "التصنيف", "البيان", "المبلغ", "المستفيد", "ملاحظة", "ملغى"],
                     [[r["paid_date"], f"{r['due_year']}/{r['due_month']:02d}", r["category"], r["description"], r["amount"],
                       r["payee"] or "", r["note"] or "", "نعم" if r["voided"] else ""] for r in rep["rows"]])


def export_retailers(conn, today=None):
    denoms = [d for d in E.denominations(conn) if d["active"]]
    rows = []
    for r in E.retailers_overview(conn, today=today):
        rows.append([r["name"], r["phone"] or ""] + [r["stock"].get(d["id"], 0) for d in denoms] +
                    [r["total_cards"], r["debt"], r["last_account_date"] or "", r["days_since"] if r["days_since"] is not None else ""])
    return csv_bytes(["البقالة", "الهاتف"] + [d["label"] for d in denoms] + ["إجمالي الكروت", "الدين المالي", "آخر محاسبة", "أيام"], rows)


def export_denominations(conn):
    an = denomination_analysis(conn)
    cells = {(c["month_id"], c["denomination_id"]): c for c in an["cells"]}
    head = ["الشهر"] + [f"{d['label']} مباع" for d in an["denominations"]] + [f"{d['label']} مبلغ" for d in an["denominations"]]
    rows = []
    for m in an["months"]:
        sold = [(cells.get((m["id"], d["id"])) or {}).get("sold", 0) for d in an["denominations"]]
        amt = [(cells.get((m["id"], d["id"])) or {}).get("amount", 0) for d in an["denominations"]]
        rows.append([m["label"]] + sold + amt)
    return csv_bytes(head, rows)


def export_debts(conn):
    return csv_bytes(["الدائن", "تاريخ الدين", "المبلغ", "المسدَّد", "المتبقي", "الحالة"],
                     [[d["creditor"], d["opened_date"], d["original_amount"], d["paid"], d["remaining"], d["status"]]
                      for d in debts_summary(conn)])


def audit_log_list(conn, limit=200, offset=0, entity=None):
    q = "SELECT id, ts, user_id, username, entity, entity_id, action, before, after, reason FROM audit_log"
    args = []
    if entity:
        q += " WHERE entity=?"
        args.append(entity)
    q += " ORDER BY id DESC LIMIT ? OFFSET ?"
    args.extend([int(limit), int(offset)])
    return [dict(r) for r in conn.execute(q, args)]
