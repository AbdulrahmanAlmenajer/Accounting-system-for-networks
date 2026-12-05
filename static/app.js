"use strict";

/* ==================== أدوات مساعدة عامة ==================== */

const ADJ_LABELS = {
  test: "تجربة",
  gift: "هدية",
  damaged: "تالف",
  lost: "مفقود",
  other: "أخرى",
};

const MOVE_LABELS = {
  opening: "رصيد افتتاحي",
  deliver: "تسليم",
  settle: "محاسبة",
  return: "ترجيع",
  payment: "دفعة مالية",
};

const PARTNER_ENTRY_LABELS = {
  cash_in: "مساهمة نقدية",
  work_in: "مساهمة عمل",
  withdrawal: "سحب",
  distribution: "توزيع أرباح",
};

const DEBT_STATUS_LABELS = {
  open: "مفتوح",
  settled: "مسدَّد",
  written_off: "مُسقط",
};

function esc(v) {
  return String(v ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmt(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
  return `<span class="num">${Number(n).toLocaleString("en-US")}</span>`;
}

function fmtPlain(n) {
  if (n === null || n === undefined || Number.isNaN(Number(n))) return "—";
  return Number(n).toLocaleString("en-US");
}

function priceStr(px100) {
  if (px100 === null || px100 === undefined) return "—";
  const v = Number(px100) / 100;
  return Number.isInteger(v) ? String(v) : v.toFixed(2).replace(/\.?0+$/, "");
}

function todayIso() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function defaultDateForMonth(monthObj) {
  if (!monthObj) return todayIso();
  const t = todayIso();
  const prefix = `${monthObj.year}-${String(monthObj.month).padStart(2, "0")}`;
  if (t.startsWith(prefix) && t <= monthObj.cutoff_date) return t;
  return monthObj.cutoff_date || `${prefix}-01`;
}

function toast(msg, kind = "ok") {
  const root = document.getElementById("toast-root");
  if (!root) return;
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  root.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 4200);
}

/* ==================== الاتصال بالخادم ==================== */

async function api(method, path, body = null, rawOpts = null) {
  const opts = {
    method,
    credentials: "same-origin",
    headers: { "X-Requested-With": "XMLHttpRequest" },
  };
  if (rawOpts && rawOpts.rawBytes !== undefined) {
    opts.body = rawOpts.rawBytes;
    opts.headers["Content-Type"] = "application/octet-stream";
  } else if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  const text = await resp.text();
  let data = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { error: text || "استجابة غير مفهومة من الخادم" };
  }
  if (!resp.ok) {
    const err = new Error(data.error || `خطأ (${resp.status})`);
    err.status = resp.status;
    err.code = data.code;
    err.details = data.details;
    if (resp.status === 401 && path !== "/api/login" && path !== "/api/me") {
      state.user = null;
      state.boot = null;
      render();
    }
    throw err;
  }
  return data;
}

/* ==================== حالة التطبيق ==================== */

const state = {
  loading: true,
  user: null,
  setupRequired: false,
  networkName: "شبكة سبأ",
  boot: null,
  route: "dashboard",
  sidebarOpen: false,
  selectedMonthId: null,
  showAdjCol: false,
  expandedLineIds: {},
  // كشف البقايل
  retailerFilterMonthId: "",
  retailerSearch: "",
  retailerSort: "name",
  retailerId: null,
  retailerTab: "settle",
  replenishOffer: null,
  // المطبوعات والمصروفات والتقارير والإعدادات
  expFilterYear: null,
  expFilterMonth: null,
  editingExpense: null,
  reportsTab: "summary",
  reportMonthId: null,
  settingsTab: "general",
  auditEntity: "",
  // بيانات الصفحات
  pageData: null,
  pageError: null,
  modal: null,
};

function isAdmin() {
  return state.user && state.user.role === "admin";
}

function monthLabelById(id) {
  const m = (state.boot?.months || []).find((x) => x.id === Number(id));
  return m ? m.label : "";
}

function activeMonthId() {
  if (state.selectedMonthId) return state.selectedMonthId;
  if (state.boot?.open_month) return state.boot.open_month.id;
  const ms = state.boot?.months || [];
  return ms.length ? ms[ms.length - 1].id : null;
}

/* ==================== دورة التحميل والتنقل ==================== */

async function initApp() {
  state.loading = true;
  render();
  try {
    const me = await api("GET", "/api/me");
    if (!me.authenticated) {
      state.user = null;
      state.boot = null;
      state.loading = false;
      render();
      return;
    }
    state.user = me.user;
    state.setupRequired = me.setup_required;
    state.networkName = me.network_name || "شبكة سبأ";
    if (state.user.must_change) {
      state.loading = false;
      render();
      return;
    }
    await loadBootstrap();
    if (!state.setupRequired) {
      await loadCurrentRoute();
    }
  } catch (err) {
    state.pageError = err.message;
  } finally {
    state.loading = false;
    render();
  }
}

async function loadBootstrap() {
  const boot = await api("GET", "/api/bootstrap");
  state.boot = boot;
  state.setupRequired = boot.setup_required;
  state.networkName = boot.network_name;
  if (!state.selectedMonthId || !boot.months.some((m) => m.id === state.selectedMonthId)) {
    state.selectedMonthId = boot.open_month
      ? boot.open_month.id
      : (boot.months.length ? boot.months[boot.months.length - 1].id : null);
  }
  if (!state.reportMonthId || !boot.months.some((m) => m.id === state.reportMonthId)) {
    state.reportMonthId = state.selectedMonthId;
  }
  if (!state.expFilterYear && boot.open_month) {
    state.expFilterYear = boot.open_month.year;
    state.expFilterMonth = boot.open_month.month;
  } else if (!state.expFilterYear && boot.months.length) {
    const last = boot.months[boot.months.length - 1];
    state.expFilterYear = last.year;
    state.expFilterMonth = last.month;
  }
}

async function navigate(route, extra = {}) {
  Object.assign(state, extra);
  state.route = route;
  state.sidebarOpen = false;
  state.pageError = null;
  await loadCurrentRoute();
  render();
}

async function loadCurrentRoute() {
  if (!state.user || state.user.must_change || state.setupRequired) return;
  state.pageError = null;
  try {
    const mid = activeMonthId();
    if (state.route === "dashboard") {
      state.pageData = await api("GET", "/api/dashboard");
    } else if (state.route === "sheet") {
      if (!mid) {
        state.pageData = null;
        return;
      }
      const [sheet, opening] = await Promise.all([
        api("GET", `/api/months/${mid}/sheet`),
        api("GET", "/api/opening"),
      ]);
      state.pageData = { sheet, opening };
    } else if (state.route === "retailers") {
      const q = state.retailerFilterMonthId ? `?month_id=${encodeURIComponent(state.retailerFilterMonthId)}` : "";
      state.pageData = await api("GET", `/api/retailers${q}`);
    } else if (state.route === "retailer") {
      state.pageData = await api("GET", `/api/retailers/${state.retailerId}`);
    } else if (state.route === "prints") {
      state.pageData = mid ? await api("GET", `/api/months/${mid}/activity`) : { prints: [], adjustments: [] };
    } else if (state.route === "expenses") {
      const q = state.expFilterYear && state.expFilterMonth
        ? `?year=${state.expFilterYear}&month=${state.expFilterMonth}`
        : "";
      state.pageData = await api("GET", `/api/expenses${q}`);
    } else if (state.route === "debts") {
      const [debts, partners] = await Promise.all([api("GET", "/api/debts"), api("GET", "/api/partners")]);
      state.pageData = { debts: debts.debts, partners: partners.partners };
    } else if (state.route === "reports") {
      const rMid = state.reportMonthId || mid;
      const [months, rep, denoms, aging, exp] = await Promise.all([
        api("GET", "/api/months"),
        rMid ? api("GET", `/api/months/${rMid}/report`) : Promise.resolve(null),
        api("GET", "/api/reports/denominations"),
        api("GET", "/api/reports/retailer-aging"),
        api("GET", "/api/expenses"),
      ]);
      state.pageData = { months: months.months, report: rep, denoms, aging: aging.rows, exp };
    } else if (state.route === "settings") {
      const [audit, users, backups] = await Promise.all([
        api("GET", `/api/audit?limit=150${state.auditEntity ? `&entity=${encodeURIComponent(state.auditEntity)}` : ""}`),
        isAdmin() ? api("GET", "/api/users") : Promise.resolve({ users: [] }),
        isAdmin() ? api("GET", "/api/backups") : Promise.resolve({ backups: [] }),
      ]);
      state.pageData = { audit: audit.entries, users: users.users, backups: backups.backups };
    }
  } catch (err) {
    state.pageError = err.message;
  }
}

/* ==================== شاشات المصادقة والإعداد ==================== */

function renderLogin() {
  return `
    <div class="auth-wrap">
      <div class="auth-card">
        <h1 style="margin:0 0 4px;font-size:22px;color:var(--bg-sidebar)">نظام حسابات شبكة سبأ</h1>
        <p style="margin:0 0 18px;color:var(--muted);font-size:13px">سجّل الدخول لإدارة المخزون والبقايل والمصروفات والأرباح</p>
        <form id="login-form">
          <div style="margin-bottom:12px">
            <label class="field-label" for="login-user">اسم المستخدم</label>
            <input id="login-user" name="username" required autocomplete="username" value="admin">
          </div>
          <div style="margin-bottom:16px">
            <label class="field-label" for="login-pass">كلمة المرور</label>
            <input id="login-pass" name="password" type="password" required autocomplete="current-password">
          </div>
          <div id="login-err"></div>
          <button type="submit" class="btn btn-primary" style="width:100%">دخول</button>
        </form>
      </div>
    </div>
  `;
}

function renderMustChangePassword() {
  return `
    <div class="auth-wrap">
      <div class="auth-card">
        <h1 style="margin:0 0 4px;font-size:20px;color:var(--bg-sidebar)">تغيير كلمة المرور الإلزامي</h1>
        <p style="margin:0 0 16px;color:var(--muted);font-size:13px">
          مرحباً ${esc(state.user.name)}. يرجى تغيير كلمة المرور المؤقتة (8 أحرف على الأقل) قبل المتابعة.
        </p>
        <form id="must-change-form">
          <div style="margin-bottom:10px">
            <label class="field-label">كلمة المرور الحالية</label>
            <input name="old_password" type="password" required>
          </div>
          <div style="margin-bottom:10px">
            <label class="field-label">كلمة المرور الجديدة</label>
            <input name="new_password" type="password" minlength="8" required>
          </div>
          <div style="margin-bottom:16px">
            <label class="field-label">تأكيد كلمة المرور الجديدة</label>
            <input name="confirm_password" type="password" minlength="8" required>
          </div>
          <div id="must-change-err"></div>
          <div class="btn-row">
            <button type="submit" class="btn btn-primary" style="flex:1">حفظ كلمة المرور</button>
            <button type="button" class="btn" data-action="logout">خروج</button>
          </div>
        </form>
      </div>
    </div>
  `;
}

function renderSetupWizard() {
  if (!isAdmin()) {
    return `
      <div class="auth-wrap">
        <div class="auth-card">
          <h2 style="margin:0 0 8px">النظام قيد التجهيز</h2>
          <p style="color:var(--muted)">لم يُكمل المدير الإعداد الأول والجرد الافتتاحي بعد.</p>
          <button class="btn" data-action="logout">تسجيل الخروج</button>
        </div>
      </div>
    `;
  }
  const boot = state.boot || {};
  const denoms = (boot.denominations || []).filter((d) => d.active);
  const defPrices = boot.default_prices || {};
  const d = new Date();
  return `
    <div class="wizard-wrap">
      <div class="card">
        <div class="page-head">
          <div>
            <h1 class="page-title">الإعداد الأول — الجرد الافتتاحي وبداية التشغيل</h1>
            <p class="page-sub">أدخل الجرد الفعلي لما عندك في المخزن وأسعار البيع للشهر الأول (يمكنك إضافة البقايل وأرصدتها بعد الحفظ مباشرة).</p>
          </div>
          <button class="btn" data-action="logout">خروج</button>
        </div>
        <div class="legend">
          <span class="legend-item"><span class="swatch swatch-input"></span> خانة كريمية = إدخال يدوي</span>
        </div>
        <form id="setup-form">
          <div class="form-grid" style="margin-bottom:16px">
            <div>
              <label class="field-label" for="setup-year">السنة</label>
              <input id="setup-year" name="year" type="number" min="2000" max="2200" value="${d.getFullYear()}" required>
            </div>
            <div>
              <label class="field-label" for="setup-month">الشهر</label>
              <input id="setup-month" name="month" type="number" min="1" max="12" value="${d.getMonth() + 1}" required>
            </div>
            <div>
              <label class="field-label" for="setup-asof">تاريخ الجرد الافتتاحي</label>
              <input id="setup-asof" name="as_of" type="date" value="${todayIso()}" required>
            </div>
          </div>

          <table class="ledger" style="margin-bottom:16px">
            <thead>
              <tr>
                <th>الفئة</th>
                <th>القيمة الاسمية</th>
                <th>المتبقي عندي (افتتاحي)</th>
                <th>السعر للشهر الأول (ريال)</th>
              </tr>
            </thead>
            <tbody>
              ${denoms.map((dm) => {
                const sug = defPrices[String(dm.value_yer)] ?? "";
                return `
                  <tr>
                    <td><strong>${esc(dm.label)}</strong></td>
                    <td class="cell-auto">${fmt(dm.value_yer)}</td>
                    <td class="cell-input-wrap">
                      <input class="cell-input" type="number" min="0" step="1" name="hand_${dm.id}" value="0" required>
                    </td>
                    <td class="cell-input-wrap">
                      <input class="cell-input" type="number" min="0.01" step="0.01" name="price_${dm.id}" value="${esc(sug)}" placeholder="اختياري">
                    </td>
                  </tr>
                `;
              }).join("")}
            </tbody>
          </table>
          <div id="setup-err"></div>
          <button type="submit" class="btn btn-primary">بدء التشغيل وفتح الشهر الأول</button>
        </form>
      </div>
    </div>
  `;
}

/* ==================== لوحة الشهر (5.5) ==================== */

function renderDelta(now, prev, suffix = "") {
  if (prev === null || prev === undefined || now === null || now === undefined) return "";
  const diff = Number(now) - Number(prev);
  if (diff === 0) return `<div class="kpi-sub">مطابق للشهر السابق</div>`;
  const sign = diff > 0 ? "+" : "-";
  return `<div class="kpi-sub">عن السابق: <span class="num">${sign}${fmtPlain(Math.abs(diff))}</span> ${esc(suffix)}</div>`;
}

function renderChartSvg(series) {
  if (!series || !series.length) {
    return `<div style="color:var(--muted);padding:16px">لا توجد بيانات أشهر كافية للرسم البياني بعد.</div>`;
  }
  const w = 680;
  const h = 210;
  const padL = 56;
  const padR = 16;
  const padT = 18;
  const padB = 42;
  const innerW = w - padL - padR;
  const innerH = h - padT - padB;
  const rawMax = Math.max(0, ...series.flatMap((s) => [s.revenue || 0, s.expenses || 0]));
  const maxV = rawMax > 0 ? Math.ceil(rawMax / 2) * 2 : 10;
  const step = innerW / series.length;
  const barW = Math.min(24, Math.max(10, step * 0.28));

  const grid = [0, 0.5, 1].map((r) => {
    const y = padT + innerH * (1 - r);
    const val = Math.round(maxV * r);
    return `
      <line x1="${padL}" y1="${y}" x2="${w - padR}" y2="${y}" stroke="#e3e8ee" stroke-width="1" />
      <text x="${padL - 6}" y="${y + 4}" text-anchor="end" font-size="10" fill="#586473">${fmtPlain(val)}</text>
    `;
  }).join("");

  const bars = series.map((s, i) => {
    const cx = padL + step * i + step / 2;
    const hRev = ((s.revenue || 0) / maxV) * innerH;
    const hExp = ((s.expenses || 0) / maxV) * innerH;
    return `
      <rect x="${cx - barW - 2}" y="${padT + innerH - hRev}" width="${barW}" height="${hRev}" rx="3" fill="#175c4f"></rect>
      <rect x="${cx + 2}" y="${padT + innerH - hExp}" width="${barW}" height="${hExp}" rx="3" fill="#c97a16"></rect>
      <text x="${cx}" y="${h - 14}" text-anchor="middle" font-size="11" fill="#24303e">${esc(s.label)}</text>
    `;
  }).join("");

  return `
    <div class="chart-box">
      <svg class="chart-svg" viewBox="0 0 ${w} ${h}" role="img" aria-label="المبيعات مقابل المخروج">
        ${grid}
        ${bars}
      </svg>
      <div class="legend" style="margin:6px 0 0">
        <span class="legend-item"><span class="swatch" style="background:#175c4f"></span> المبيعات</span>
        <span class="legend-item"><span class="swatch" style="background:#c97a16"></span> المخروج</span>
      </div>
    </div>
  `;
}

function renderDashboard() {
  const d = state.pageData;
  if (!d) return "";
  const c = d.cards;
  const p = d.previous;
  return `
    <div class="page-head">
      <div>
        <h1 class="page-title">لوحة الشهر — ${esc(d.month.label)}</h1>
        <p class="page-sub">
          الحالة: ${d.month.status === "open"
            ? `<span class="badge badge-green">مفتوح</span>`
            : `<span class="badge badge-grey">مقفل</span>`}
        </p>
      </div>
      <div class="btn-row">
        <button class="btn btn-primary" data-action="nav" data-route="sheet">فتح ورقة الشهر</button>
        ${isAdmin() && !d.has_open_month ? `<button class="btn" data-action="open-next-modal">فتح الشهر التالي</button>` : ""}
      </div>
    </div>

    <div class="grid-kpis">
      <div class="kpi-card">
        <div class="kpi-label">الكروت المباعة</div>
        <div class="kpi-val">${fmt(c.sold)} <small style="font-weight:400;font-size:12px">كرت</small></div>
        ${renderDelta(c.sold, p?.sold, "كرت")}
      </div>
      <div class="kpi-card">
        <div class="kpi-label">مبلغ المبيعات</div>
        <div class="kpi-val">${fmt(c.revenue)} <small style="font-weight:400;font-size:12px">ريال</small></div>
        ${renderDelta(c.revenue, p?.revenue, "ريال")}
      </div>
      <div class="kpi-card">
        <div class="kpi-label">الكروت المطبوعة</div>
        <div class="kpi-val">${fmt(c.printed)}</div>
        ${renderDelta(c.printed, p?.printed, "كرت")}
      </div>
      <div class="kpi-card">
        <div class="kpi-label">المتبقي (عندي / عند البقايل)</div>
        <div class="kpi-val">${c.hand === null ? "غير مجرود" : fmt(c.hand)} / ${fmt(c.retailers_cards)}</div>
        <div class="kpi-sub">إجمالي: ${c.hand === null ? "—" : fmt(c.hand + c.retailers_cards)} كرت</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">المخروج (المصروفات)</div>
        <div class="kpi-val">${fmt(c.expenses)} <small style="font-weight:400;font-size:12px">ريال</small></div>
        ${renderDelta(c.expenses, p?.expenses, "ريال")}
      </div>
      <div class="kpi-card">
        <div class="kpi-label">راتب الإدارة</div>
        <div class="kpi-val">${fmt(c.mgmt_salary)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">القابل للتوزيع</div>
        <div class="kpi-val" style="${c.distributable < 0 ? "color:var(--red-fg)" : ""}">${fmt(c.distributable)}</div>
        ${renderDelta(c.distributable, p?.distributable, "ريال")}
      </div>
      <div class="kpi-card">
        <div class="kpi-label">حصة الشريك</div>
        <div class="kpi-val">${fmt(c.share_each)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">ديون البقايل الحالية</div>
        <div class="kpi-val">${fmt(c.retailers_debt)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">التنبيهات</div>
        <div class="kpi-val">
          <span class="badge ${c.alerts_red ? "badge-red" : "badge-green"}">أحمر: ${fmtPlain(c.alerts_red)}</span>
          <span class="badge ${c.alerts_yellow ? "badge-yellow" : "badge-grey"}">أصفر: ${fmtPlain(c.alerts_yellow)}</span>
        </div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">خطوات ورقة الشهر</div>
      <div class="steps-strip">
        ${d.steps.map((s) => `
          <div class="step-pill ${s.status === "done" ? "done" : ""}" data-action="nav" data-route="sheet">
            <span class="step-num">${s.status === "done" ? "✓" : s.n}</span>
            <span>${esc(s.title)}</span>
          </div>
        `).join("")}
      </div>
    </div>

    <div class="grid-2">
      <div class="card">
        <div class="card-title">المبيعات مقابل المخروج (آخر 6 أشهر)</div>
        ${renderChartSvg(d.series)}
      </div>

      <div class="card">
        <div class="card-title">بقايل متأخرة عن المحاسبة</div>
        ${d.stale_retailers.length ? `
          <table class="ledger">
            <thead>
              <tr><th>البقالة</th><th>منذ</th><th>كروت عندها</th><th>فتح</th></tr>
            </thead>
            <tbody>
              ${d.stale_retailers.map((r) => `
                <tr class="row-stale">
                  <td class="text-right"><strong>${esc(r.name)}</strong></td>
                  <td class="cell-red">${fmt(r.days)} يوم</td>
                  <td>${fmt(r.cards)}</td>
                  <td><button class="btn btn-sm" data-action="open-retailer" data-id="${r.id}">صفحة البقالة</button></td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        ` : `<div class="alert alert-green">لا توجد بقايل متأخرة عن الحد المحدد.</div>`}
      </div>
    </div>
  `;
}

/* ==================== ورقة الشهر (5.1) ==================== */

function renderMonthSheet() {
  const data = state.pageData;
  const months = state.boot?.months || [];
  if (!data || !data.sheet) {
    return `<div class="card">لا توجد أشهر مسجلة.</div>`;
  }
  const sh = data.sheet;
  const m = sh.month;
  const editable = !sh.closed && isAdmin();
  const t = sh.totals;
  const inc = sh.income;
  const showAdj = state.showAdjCol || sh.lines.some((ln) => ln.C > 0);
  const opening = data.opening;

  return `
    <div class="page-head">
      <div>
        <h1 class="page-title">ورقة الشهر — ${esc(sh.label)}</h1>
        <p class="page-sub">
          ${sh.closed
            ? `<span class="badge badge-grey">مقفل (أرقام مجمَّدة)</span>`
            : `<span class="badge badge-green">مفتوح</span>`}
          · تاريخ القطع: <span class="num">${esc(m.cutoff_date)}</span>
          ${m.close_note ? ` · ملاحظة الإقفال: ${esc(m.close_note)}` : ""}
        </p>
      </div>
      <div class="btn-row no-print">
        <select id="sheet-month-select" style="width:auto;min-width:170px">
          ${months.map((mo) => `<option value="${mo.id}" ${mo.id === m.id ? "selected" : ""}>${esc(mo.label)} (${mo.status === "open" ? "مفتوح" : "مقفل"})</option>`).join("")}
        </select>
        ${isAdmin() && !state.boot?.open_month ? `<button class="btn btn-primary" data-action="open-next-modal">فتح الشهر التالي</button>` : ""}
        ${isAdmin() && sh.closed ? `<button class="btn btn-danger-outline" data-action="reopen-month-modal" data-id="${m.id}">إعادة فتح الشهر</button>` : ""}
        <a class="btn" href="/api/export/month/${m.id}.csv">تصدير Excel (CSV)</a>
        <button class="btn" data-action="open-print-report" data-id="${m.id}">ملخص للطباعة</button>
      </div>
    </div>

    <div class="legend no-print">
      <span class="legend-item"><span class="swatch swatch-input"></span> كريمي = إدخال يدوي</span>
      <span class="legend-item"><span class="swatch swatch-auto"></span> رمادي = محسوب آلياً</span>
      <span class="legend-item"><span class="swatch swatch-red"></span> أحمر = خطأ أو فرق جرد</span>
      <span class="legend-item"><span class="swatch swatch-yellow"></span> أصفر = تنبيه</span>
    </div>

    <div class="steps-strip no-print">
      ${sh.steps.map((s) => `
        <a class="step-pill ${s.status === "done" ? "done" : ""}" href="#step-${s.n}" style="text-decoration:none;color:inherit">
          <span class="step-num">${s.status === "done" ? "✓" : s.n}</span>
          <span>${esc(s.title)}</span>
        </a>
      `).join("")}
    </div>

    <!-- الخطوة 1: الأسعار -->
    <div class="step-section no-print" id="step-1">
      <div class="step-header">
        <span>1. الأسعار</span>
        ${sh.steps[0].status === "done" ? `<span class="badge badge-green">✓ مكتملة</span>` : `<span class="badge badge-yellow">أدخل الأسعار المفقودة</span>`}
      </div>
      <div class="step-body">
        <form id="prices-form">
          <div class="table-wrap">
            <table class="ledger">
              <thead>
                <tr>
                  <th>الفئة</th>
                  <th>القيمة الاسمية</th>
                  <th>السعر للشهر (ريال)</th>
                  <th>نسبة الخصم (للعلم)</th>
                  <th>المصدر</th>
                </tr>
              </thead>
              <tbody>
                ${sh.lines.map((ln) => `
                  <tr>
                    <td><strong>${esc(ln.label)}</strong></td>
                    <td class="cell-auto">${fmt(ln.value)}</td>
                    <td class="${editable ? "cell-input-wrap" : "cell-auto"}">
                      ${editable
                        ? `<input class="cell-input" type="number" step="0.01" min="0.01" name="price_${ln.denomination_id}" value="${ln.P !== null ? esc(priceStr(ln.P)) : ""}" placeholder="—">`
                        : fmtPlain(ln.P !== null ? priceStr(ln.P) : null)}
                    </td>
                    <td class="cell-auto">${ln.discount_pct !== null ? `<span class="num">${ln.discount_pct}%</span>` : "—"}</td>
                    <td class="cell-auto">${ln.P === null ? "غير محدد" : (ln.P_suggested ? "مقترح من السابق" : "محفوظ")}</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
          ${editable ? `<div class="btn-row" style="margin-top:10px"><button type="submit" class="btn btn-primary btn-sm">حفظ الأسعار</button></div>` : ""}
        </form>
      </div>
    </div>

    <!-- الخطوة 2: المطبوع والتسويات -->
    <div class="step-section no-print" id="step-2">
      <div class="step-header">
        <span>2. المطبوع والتسويات</span>
        <div class="btn-row">
          <span class="badge badge-grey">المطبوع: ${fmt(t.B)} · التسويات: ${fmt(t.C)}</span>
          <button class="btn btn-sm" data-action="nav" data-route="prints">فتح شاشة المطبوعات والتسويات</button>
        </div>
      </div>
    </div>

    <!-- الخطوة 3: الجرد -->
    <div class="step-section no-print" id="step-3">
      <div class="step-header">
        <span>3. الجرد (المتبقي عندك عند الإقفال)</span>
        ${sh.steps[2].status === "done" ? `<span class="badge badge-green">✓ مكتمل</span>` : `<span class="badge badge-red">مطلوب إدخال الجرد</span>`}
      </div>
      <div class="step-body">
        <form id="counts-form">
          <div class="table-wrap">
            <table class="ledger">
              <thead>
                <tr>
                  <th>الفئة</th>
                  <th>المتوقع عندك</th>
                  <th>المتبقي عندك (العد الفعلي)</th>
                  <th>المتبقي عند البقايل (آلي)</th>
                </tr>
              </thead>
              <tbody>
                ${sh.lines.map((ln) => `
                  <tr>
                    <td><strong>${esc(ln.label)}</strong></td>
                    <td class="cell-auto">${fmt(ln.expected_hand)}</td>
                    <td class="${editable ? "cell-input-wrap" : "cell-auto"}">
                      ${editable
                        ? `<input class="cell-input" type="number" min="0" step="1" name="count_${ln.denomination_id}" value="${ln.E !== null ? ln.E : ""}" placeholder="أدخل العدد">`
                        : fmt(ln.E)}
                    </td>
                    <td class="cell-auto">${fmt(ln.F)}</td>
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
          ${editable ? `<div class="btn-row" style="margin-top:10px"><button type="submit" class="btn btn-primary btn-sm">حفظ الجرد</button></div>` : ""}
        </form>
        ${opening && opening.editable && isAdmin() ? `
          <details style="margin-top:12px">
            <summary style="cursor:pointer;font-weight:600;color:var(--accent)">تعديل الجرد الافتتاحي عندي (متاح ما دام الشهر الأول مفتوحاً فقط)</summary>
            <form id="opening-edit-form" style="margin-top:10px">
              <div class="form-grid">
                ${(opening.denominations || []).filter((d) => d.active || opening.hand[d.id] !== undefined).map((d) => `
                  <div>
                    <label class="field-label">${esc(d.label)}</label>
                    <input type="number" min="0" step="1" name="op_${d.id}" value="${opening.hand[d.id] ?? 0}">
                  </div>
                `).join("")}
              </div>
              <button type="submit" class="btn btn-sm" style="margin-top:10px">تحديث الجرد الافتتاحي</button>
            </form>
          </details>
        ` : ""}
      </div>
    </div>

    <!-- الخطوة 4: المخروج -->
    <div class="step-section no-print" id="step-4">
      <div class="step-header">
        <span>4. المخروج (مصروفات الشهر شاملة المعدات والتوسعة)</span>
        <div class="btn-row">
          <span class="badge badge-grey">الإجمالي: ${fmt(inc.expenses_total)} ريال</span>
          <button class="btn btn-sm" data-action="nav" data-route="expenses">فتح شاشة المصروفات</button>
        </div>
      </div>
    </div>

    <!-- الخطوة 5: راتب الإدارة -->
    <div class="step-section no-print" id="step-5">
      <div class="step-header">
        <span>5. راتب الإدارة وسداد الديون وتاريخ القطع</span>
        <span class="badge badge-grey">الراتب: ${fmt(inc.mgmt_salary)} · سداد ديون: ${fmt(inc.debt_payment)}</span>
      </div>
      <div class="step-body">
        <form id="finance-form">
          <div class="form-grid">
            <div>
              <label class="field-label">راتب الإدارة (ريال)</label>
              <input type="number" min="0" step="1" name="mgmt_salary" value="${inc.mgmt_salary}" ${editable ? "" : "disabled"}>
            </div>
            <div>
              <label class="field-label">إيرادات أخرى (ريال)</label>
              <input type="number" min="0" step="1" name="other_revenue" value="${inc.other_revenue}" ${editable ? "" : "disabled"}>
            </div>
            <div>
              <label class="field-label">تاريخ القطع</label>
              <input type="date" name="cutoff_date" value="${esc(m.cutoff_date)}" ${editable ? "" : "disabled"}>
            </div>
            <div>
              <label class="field-label">ملاحظة الشهر</label>
              <input type="text" name="note" value="${esc(inc.note || "")}" ${editable ? "" : "disabled"}>
            </div>
          </div>
          ${editable ? `<div class="btn-row" style="margin-top:10px"><button type="submit" class="btn btn-primary btn-sm">حفظ البيانات المالية</button></div>` : ""}
        </form>
      </div>
    </div>

    <!-- الخطوة 6: المراجعة والإقفال -->
    <div class="step-section" id="step-6">
      <div class="step-header">
        <span>6. المراجعة والجدول الرئيسي وقائمة الدخل</span>
        <div class="btn-row no-print">
          <button class="btn btn-sm" data-action="toggle-adj">${state.showAdjCol ? "إخفاء عمود التسويات" : "إظهار عمود التسويات"}</button>
          ${editable
            ? `<button class="btn btn-primary btn-sm" data-action="close-month-modal" data-id="${m.id}" ${sh.can_close ? "" : "disabled"}>إقفال الشهر</button>`
            : ""}
        </div>
      </div>
      <div class="step-body">
        ${sh.alerts.map((a) => `
          <div class="alert alert-${a.level === "block" || a.level === "red" ? "red" : "yellow"}">
            <span><strong>${esc(a.code)}:</strong> ${esc(a.message)}</span>
          </div>
        `).join("")}
        ${!sh.alerts.length ? `<div class="alert alert-green no-print">الأرقام متطابقة ولا توجد أي تنبيهات.</div>` : ""}

        <div class="table-wrap desktop-table">
          <table class="ledger">
            <thead>
              <tr>
                <th rowspan="2">الفئة</th>
                <th class="group-head">أول الشهر</th>
                <th class="group-head" colspan="${showAdj ? 3 : 2}">الحركة</th>
                <th class="group-head" colspan="3">آخر الشهر</th>
                <th class="group-head" colspan="4">النتيجة</th>
                <th rowspan="2" class="no-print">تفاصيل</th>
              </tr>
              <tr>
                <th>متبقي السابق</th>
                <th>المطبوع</th>
                ${showAdj ? "<th>تسويات (−)</th>" : ""}
                <th>المتاح</th>
                <th>متبقي عندي</th>
                <th>عند البقايل</th>
                <th>إجمالي المتبقي</th>
                <th>المباع</th>
                <th>السعر</th>
                <th>المبلغ</th>
                <th>فرق الجرد</th>
              </tr>
            </thead>
            <tbody>
              ${sh.lines.map((ln) => {
                const negSold = ln.H !== null && ln.H < 0;
                const hasVar = ln.variance !== null && ln.variance !== 0;
                const expOpen = !!state.expandedLineIds[ln.denomination_id];
                return `
                  <tr>
                    <td><strong>${esc(ln.label)}</strong></td>
                    <td class="cell-auto">${fmt(ln.A)}</td>
                    <td class="cell-auto">${fmt(ln.B)}</td>
                    ${showAdj ? `<td class="cell-auto">${fmt(ln.C)}</td>` : ""}
                    <td class="cell-auto">${fmt(ln.D)}</td>
                    <td class="${editable ? "cell-input-wrap" : "cell-auto"}">${ln.E === null ? "—" : fmt(ln.E)}</td>
                    <td class="cell-auto">${fmt(ln.F)}</td>
                    <td class="cell-auto">${fmt(ln.G)}</td>
                    <td class="${negSold ? "cell-red" : "cell-auto"}">${fmt(ln.H)}</td>
                    <td class="cell-auto">${esc(priceStr(ln.P))}</td>
                    <td class="cell-auto">${fmt(ln.M)}</td>
                    <td class="${hasVar ? "cell-red" : "cell-auto"}">${fmt(ln.variance)}</td>
                    <td class="no-print">
                      <button class="btn btn-sm" data-action="toggle-line-detail" data-id="${ln.denomination_id}">${expOpen ? "إخفاء" : "التفاصيل"}</button>
                    </td>
                  </tr>
                  ${expOpen ? `
                    <tr class="detail-row">
                      <td colspan="${showAdj ? 13 : 12}">
                        أول الشهر: عندي ${fmt(ln.A1)} + عند البقايل ${fmt(ln.A2)} = ${fmt(ln.A)}
                        &nbsp;|&nbsp; حركة البقايل: سُلِّم ${fmt(ln.delivered)}، حوسب ${fmt(ln.settled)}، رُجِّع ${fmt(ln.returned)}
                        &nbsp;|&nbsp; المتوقع عندي: ${fmt(ln.expected_hand)} &nbsp;|&nbsp; المعدود عندي: ${fmt(ln.E)}
                        &nbsp;|&nbsp; فرق الجرد: ${fmt(ln.variance)}
                      </td>
                    </tr>
                  ` : ""}
                `;
              }).join("")}
              <tr class="row-total">
                <td>الإجمالي</td>
                <td>${fmt(t.A)}</td>
                <td>${fmt(t.B)}</td>
                ${showAdj ? `<td>${fmt(t.C)}</td>` : ""}
                <td>${fmt(t.D)}</td>
                <td>${fmt(t.E)}</td>
                <td>${fmt(t.F)}</td>
                <td>${fmt(t.G)}</td>
                <td>${fmt(t.H)}</td>
                <td>—</td>
                <td>${fmt(t.M)}</td>
                <td class="${t.variance ? "cell-red" : ""}">${fmt(t.variance)}</td>
                <td class="no-print"></td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- عرض البطاقات للجوال -->
        <div class="mobile-cards">
          ${sh.lines.map((ln) => `
            <div class="m-card">
              <div class="m-card-head">
                <span>${esc(ln.label)}</span>
                <span>المبلغ: ${fmt(ln.M)} ريال</span>
              </div>
              <div class="m-kv">
                <div class="m-kv-item auto"><span>أول الشهر</span><span>${fmt(ln.A)}</span></div>
                <div class="m-kv-item auto"><span>المطبوع</span><span>${fmt(ln.B)}</span></div>
                <div class="m-kv-item auto"><span>المتاح</span><span>${fmt(ln.D)}</span></div>
                <div class="m-kv-item"><span>عندي</span><span>${fmt(ln.E)}</span></div>
                <div class="m-kv-item auto"><span>عند البقايل</span><span>${fmt(ln.F)}</span></div>
                <div class="m-kv-item ${ln.H !== null && ln.H < 0 ? "red" : "auto"}"><span>المباع</span><span>${fmt(ln.H)}</span></div>
                <div class="m-kv-item auto"><span>السعر</span><span>${esc(priceStr(ln.P))}</span></div>
                <div class="m-kv-item ${ln.variance ? "red" : "auto"}"><span>فرق الجرد</span><span>${fmt(ln.variance)}</span></div>
              </div>
            </div>
          `).join("")}
        </div>

        <h3 style="margin:18px 0 8px">قائمة الدخل وتوزيع الأرباح</h3>
        <table class="ledger income-table">
          <tbody>
            <tr><td>مبيعات الكروت</td><td class="cell-auto">${fmt(inc.sales)}</td></tr>
            <tr><td>(+) إيرادات أخرى</td><td class="cell-auto">${fmt(inc.other_revenue)}</td></tr>
            <tr><td>(−) المخروج (يشمل المعدات والتوسعة)</td><td class="cell-auto">${fmt(inc.expenses_total)}</td></tr>
            <tr><td>= الربح قبل راتب الإدارة</td><td class="cell-auto">${fmt(inc.profit_before_salary)}</td></tr>
            <tr><td>(−) راتب الإدارة</td><td class="cell-auto">${fmt(inc.mgmt_salary)}</td></tr>
            <tr><td>(−) سداد ديون الشبكة</td><td class="cell-auto">${fmt(inc.debt_payment)}</td></tr>
            <tr><td>= الربح الخام للتوزيع</td><td class="cell-auto">${fmt(inc.gross)}</td></tr>
            <tr><td>(+/−) المُرحَّل من الشهر السابق</td><td class="cell-auto">${fmt(inc.carry_in)}</td></tr>
            <tr class="row-total">
              <td>= القابل للتوزيع</td>
              <td class="${inc.distributable < 0 ? "cell-red" : ""}">${fmt(inc.distributable)}</td>
            </tr>
            <tr><td>حصة كل شريك (${fmt(inc.partners_n)} شركاء)</td><td class="cell-auto">${fmt(inc.share_each)}</td></tr>
            <tr><td>المُرحَّل للشهر التالي (${inc.carry_out < 0 ? "عجز" : "كسور"})</td><td class="cell-auto">${fmt(inc.carry_out)}</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  `;
}

/* ==================== كشف البقايل وصفحة البقالة (5.2) ==================== */

function renderRetailers() {
  const d = state.pageData;
  if (!d) return "";
  const denoms = (d.denominations || []).filter((x) => x.active || (d.totals && d.totals[x.id]));
  const months = state.boot?.months || [];
  let rows = [...(d.retailers || [])];
  if (state.retailerSearch.trim()) {
    const q = state.retailerSearch.trim().toLowerCase();
    rows = rows.filter((r) => r.name.toLowerCase().includes(q) || (r.phone || "").toLowerCase().includes(q));
  }
  if (state.retailerSort === "oldest") {
    rows.sort((a, b) => (b.days_since ?? -1) - (a.days_since ?? -1));
  } else if (state.retailerSort === "debt") {
    rows.sort((a, b) => b.debt - a.debt);
  }

  return `
    <div class="page-head">
      <div>
        <h1 class="page-title">كشف البقايل</h1>
        <p class="page-sub">المخزون الموزع عند البقايل والديون المالية وآخر محاسبة</p>
      </div>
      <div class="btn-row">
        ${isAdmin() ? `<button class="btn btn-primary" data-action="direct-sale-modal">بيع مباشر</button>` : ""}
        ${isAdmin() ? `<button class="btn" data-action="new-retailer-modal">+ بقالة جديدة</button>` : ""}
        <a class="btn" href="/api/export/retailers.csv">تصدير CSV</a>
      </div>
    </div>

    <div class="card">
      <div class="form-grid" style="margin-bottom:14px">
        <div>
          <label class="field-label">بحث بالاسم أو الهاتف</label>
          <input id="ret-search" value="${esc(state.retailerSearch)}" placeholder="ابحث عن بقالة...">
        </div>
        <div>
          <label class="field-label">الترتيب</label>
          <select id="ret-sort">
            <option value="name" ${state.retailerSort === "name" ? "selected" : ""}>بالاسم</option>
            <option value="oldest" ${state.retailerSort === "oldest" ? "selected" : ""}>الأقدم محاسبة أولاً</option>
            <option value="debt" ${state.retailerSort === "debt" ? "selected" : ""}>الأعلى ديناً</option>
          </select>
        </div>
        <div>
          <label class="field-label">كما في نهاية شهر</label>
          <select id="ret-month-filter">
            <option value="">الوضع الحالي (الآن)</option>
            ${months.map((mo) => `<option value="${mo.id}" ${String(state.retailerFilterMonthId) === String(mo.id) ? "selected" : ""}>${esc(mo.label)} (${mo.cutoff_date})</option>`).join("")}
          </select>
        </div>
      </div>

      <div class="table-wrap desktop-table">
        <table class="ledger">
          <thead>
            <tr>
              <th>#</th>
              <th>البقالة</th>
              <th>الهاتف</th>
              ${denoms.map((dm) => `<th>${esc(dm.label)}</th>`).join("")}
              <th>إجمالي الكروت</th>
              <th>الدين المالي</th>
              <th>آخر محاسبة</th>
              <th>إجراءات</th>
            </tr>
          </thead>
          <tbody>
            ${rows.map((r, i) => `
              <tr class="${r.stale ? "row-stale" : ""}">
                <td>${i + 1}</td>
                <td class="text-right">
                  <strong>${esc(r.name)}</strong>
                  ${r.is_direct ? `<span class="badge badge-grey">مباشر</span>` : ""}
                  ${!r.active ? `<span class="badge badge-red">موقوفة</span>` : ""}
                </td>
                <td>${esc(r.phone || "—")}</td>
                ${denoms.map((dm) => `<td class="cell-auto">${fmt(r.stock[dm.id] || 0)}</td>`).join("")}
                <td class="cell-auto"><strong>${fmt(r.total_cards)}</strong></td>
                <td class="${r.debt > 0 ? "cell-yellow" : "cell-auto"}">${fmt(r.debt)}</td>
                <td class="${r.stale ? "cell-red" : "cell-auto"}">
                  ${r.last_account_date ? `<span class="num">${esc(r.last_account_date)}</span>` : "—"}
                  ${r.days_since !== null ? `<div style="font-size:11px">(${fmt(r.days_since)} يوم)</div>` : ""}
                </td>
                <td><button class="btn btn-sm btn-primary" data-action="open-retailer" data-id="${r.id}">فتح الصفحة</button></td>
              </tr>
            `).join("")}
            <tr class="row-total">
              <td colspan="3" class="text-right">إجمالي ما عند كل البقايل (يغذي ورقة الشهر)</td>
              ${denoms.map((dm) => `<td>${fmt(d.totals[dm.id] || 0)}</td>`).join("")}
              <td>${fmt(d.total_cards)}</td>
              <td>${fmt(d.total_debt)}</td>
              <td colspan="2"></td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="mobile-cards">
        ${rows.map((r) => `
          <div class="m-card" style="${r.stale ? "border-color:var(--red-border);background:#fff7f7" : ""}">
            <div class="m-card-head">
              <span>${esc(r.name)} ${r.stale ? `<span class="badge badge-red">متأخرة ${fmt(r.days_since)}ي</span>` : ""}</span>
              <button class="btn btn-sm btn-primary" data-action="open-retailer" data-id="${r.id}">فتح</button>
            </div>
            <div class="m-kv">
              <div class="m-kv-item auto"><span>إجمالي الكروت</span><span>${fmt(r.total_cards)}</span></div>
              <div class="m-kv-item ${r.debt > 0 ? "" : "auto"}"><span>الدين</span><span>${fmt(r.debt)}</span></div>
              ${denoms.map((dm) => (r.stock[dm.id] ? `<div class="m-kv-item auto"><span>${esc(dm.label)}</span><span>${fmt(r.stock[dm.id])}</span></div>` : "")).join("")}
            </div>
          </div>
        `).join("")}
      </div>
    </div>
  `;
}

function renderRetailerDetail() {
  const d = state.pageData;
  if (!d || !d.retailer) return "";
  const r = d.retailer;
  const denoms = (d.denominations || []).filter((x) => x.active || r.stock[x.id] || r.quota[x.id]);
  const prices = d.prices || {};
  const om = state.boot?.open_month;
  const defDate = defaultDateForMonth(om);

  return `
    <div class="page-head">
      <div>
        <h1 class="page-title">${esc(r.name)} ${!r.active ? `<span class="badge badge-red">موقوفة</span>` : ""}</h1>
        <p class="page-sub">
          الهاتف: ${esc(r.phone || "—")} · الدين المالي: <strong>${fmt(r.debt)} ريال</strong>
          · إجمالي الكروت عندها: <strong>${fmt(r.total_cards)}</strong>
          ${r.last_account_date ? ` · آخر محاسبة: <span class="num">${esc(r.last_account_date)}</span>` : ""}
        </p>
      </div>
      <div class="btn-row">
        <button class="btn" data-action="nav" data-route="retailers">العودة لكشف البقايل</button>
        ${isAdmin() ? `<button class="btn" data-action="edit-retailer-modal">تعديل البيانات والحصص</button>` : ""}
        ${isAdmin() ? `<button class="btn" data-action="retailer-opening-modal">رصيد / دين افتتاحي</button>` : ""}
      </div>
    </div>

    <div class="card">
      <div class="card-title">الموجود عند البقالة والحصة المعتادة</div>
      <div class="table-wrap">
        <table class="ledger">
          <thead>
            <tr>
              <th>الفئة</th>
              ${denoms.map((dm) => `<th>${esc(dm.label)}</th>`).join("")}
            </tr>
          </thead>
          <tbody>
            <tr>
              <td><strong>عندها الآن</strong></td>
              ${denoms.map((dm) => `<td class="cell-auto">${fmt(r.stock[dm.id] || 0)}</td>`).join("")}
            </tr>
            <tr>
              <td><strong>الحصة المعتادة</strong></td>
              ${denoms.map((dm) => `<td class="cell-auto">${fmt(r.quota[dm.id] || 0)}</td>`).join("")}
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    ${isAdmin() && om ? `
      <div class="card">
        <div class="tabs">
          <button class="tab-btn ${state.retailerTab === "settle" ? "active" : ""}" data-action="ret-tab" data-tab="settle">محاسبة (+ تسليم تكملة)</button>
          <button class="tab-btn ${state.retailerTab === "deliver" ? "active" : ""}" data-action="ret-tab" data-tab="deliver">تسليم كروت</button>
          <button class="tab-btn ${state.retailerTab === "return" ? "active" : ""}" data-action="ret-tab" data-tab="return">ترجيع كروت</button>
          <button class="tab-btn ${state.retailerTab === "payment" ? "active" : ""}" data-action="ret-tab" data-tab="payment">دفعة مالية</button>
        </div>

        ${state.replenishOffer ? `
          <div class="alert alert-green" style="display:block">
            <div style="margin-bottom:8px">
              <strong>تمت المحاسبة بنجاح!</strong> المستحق: ${fmt(state.replenishOffer.due)} ريال،
              المقبوض: ${fmt(state.replenishOffer.paid)} ريال،
              الدين الحالي: ${fmt(state.replenishOffer.debt)} ريال.
              هل تريد <strong>تسليم تكملة</strong> للوصول للحصة المعتادة؟
            </div>
            <form id="replenish-form">
              <div class="form-grid" style="margin-bottom:10px">
                <div>
                  <label class="field-label">تاريخ التسليم</label>
                  <input type="date" name="date" value="${esc(state.replenishOffer.date)}" required>
                </div>
                ${denoms.map((dm) => {
                  const have = r.stock[dm.id] || 0;
                  const sug = Math.max(0, (r.quota[dm.id] || 0) - have);
                  return `
                    <div>
                      <label class="field-label">${esc(dm.label)} (عندها ${have} / الحصة ${r.quota[dm.id] || 0})</label>
                      <input type="number" min="0" step="1" name="rep_${dm.id}" value="${sug}">
                    </div>
                  `;
                }).join("")}
              </div>
              <div class="btn-row">
                <button type="submit" class="btn btn-primary btn-sm">حفظ تسليم التكملة</button>
                <button type="button" class="btn btn-sm" data-action="dismiss-replenish">تخطي الآن</button>
              </div>
            </form>
          </div>
        ` : ""}

        ${state.retailerTab === "settle" ? `
          <form id="ret-settle-form">
            <div class="form-grid" style="margin-bottom:12px">
              <div>
                <label class="field-label">تاريخ المحاسبة</label>
                <input type="date" name="date" value="${esc(defDate)}" required>
              </div>
              <div>
                <label class="field-label">ملاحظة</label>
                <input type="text" name="note" placeholder="اختياري">
              </div>
            </div>
            <table class="ledger" style="margin-bottom:12px">
              <thead>
                <tr><th>الفئة</th><th>عندها</th><th>الذي باعته</th><th>السعر</th><th>المستحق</th></tr>
              </thead>
              <tbody>
                ${denoms.map((dm) => {
                  const have = r.stock[dm.id] || 0;
                  const px = prices[dm.id] ?? null;
                  return `
                    <tr>
                      <td><strong>${esc(dm.label)}</strong></td>
                      <td class="cell-auto">${fmt(have)}</td>
                      <td class="cell-input-wrap">
                        <input class="cell-input settle-qty" type="number" min="0" max="${have}" step="1"
                          data-did="${dm.id}" data-px="${px ?? ""}" name="settle_${dm.id}" value="0">
                      </td>
                      <td class="cell-auto">${esc(priceStr(px))}</td>
                      <td class="cell-auto settle-due" data-due-for="${dm.id}">0</td>
                    </tr>
                  `;
                }).join("")}
              </tbody>
            </table>
            <div class="form-grid">
              <div>
                <label class="field-label">إجمالي المستحق (آلي)</label>
                <input id="settle-total-due" readonly value="0">
              </div>
              <div>
                <label class="field-label">المقبوض (الافتراضي = المستحق كاملاً)</label>
                <input id="settle-paid" name="paid" type="number" min="0" step="1" value="0" data-auto="1">
              </div>
              <div>
                <label class="field-label">الدين المتوقع بعد العملية</label>
                <input id="settle-new-debt" readonly data-base-debt="${r.debt}" value="${fmtPlain(r.debt)}">
              </div>
            </div>
            <div class="btn-row" style="margin-top:12px">
              <button type="submit" class="btn btn-primary">حفظ المحاسبة</button>
            </div>
          </form>
        ` : ""}

        ${state.retailerTab === "deliver" ? `
          <form id="ret-deliver-form">
            <div class="form-grid" style="margin-bottom:12px">
              <div>
                <label class="field-label">تاريخ التسليم</label>
                <input type="date" name="date" value="${esc(defDate)}" required>
              </div>
              <div>
                <label class="field-label">ملاحظة</label>
                <input type="text" name="note" placeholder="اختياري">
              </div>
              <div>
                <button type="button" class="btn btn-sm" data-action="fill-quota-deliver">ملء حسب الحصة المعتادة</button>
              </div>
            </div>
            <div class="form-grid" style="margin-bottom:12px">
              ${denoms.map((dm) => `
                <div>
                  <label class="field-label">${esc(dm.label)} (عندها ${r.stock[dm.id] || 0})</label>
                  <input type="number" min="0" step="1" class="deliv-input" data-suggest="${Math.max(0, (r.quota[dm.id] || 0) - (r.stock[dm.id] || 0))}" name="del_${dm.id}" value="0">
                </div>
              `).join("")}
            </div>
            <button type="submit" class="btn btn-primary">حفظ التسليم</button>
          </form>
        ` : ""}

        ${state.retailerTab === "return" ? `
          <form id="ret-return-form">
            <div class="form-grid" style="margin-bottom:12px">
              <div>
                <label class="field-label">تاريخ الترجيع</label>
                <input type="date" name="date" value="${esc(defDate)}" required>
              </div>
              <div>
                <label class="field-label">ملاحظة</label>
                <input type="text" name="note" placeholder="اختياري">
              </div>
            </div>
            <div class="form-grid" style="margin-bottom:12px">
              ${denoms.map((dm) => {
                const have = r.stock[dm.id] || 0;
                return `
                  <div>
                    <label class="field-label">${esc(dm.label)} (عندها ${have})</label>
                    <input type="number" min="0" max="${have}" step="1" name="ret_${dm.id}" value="0">
                  </div>
                `;
              }).join("")}
            </div>
            <button type="submit" class="btn btn-primary">حفظ الترجيع</button>
          </form>
        ` : ""}

        ${state.retailerTab === "payment" ? `
          <form id="ret-payment-form">
            <div class="form-grid">
              <div>
                <label class="field-label">تاريخ الدفعة</label>
                <input type="date" name="date" value="${esc(defDate)}" required>
              </div>
              <div>
                <label class="field-label">المبلغ (ريال)</label>
                <input type="number" min="1" step="1" name="amount" value="${r.debt > 0 ? r.debt : ""}" required>
              </div>
              <div>
                <label class="field-label">ملاحظة</label>
                <input type="text" name="note" placeholder="اختياري">
              </div>
              <div>
                <button type="submit" class="btn btn-primary">تسجيل الدفعة</button>
              </div>
            </div>
          </form>
        ` : ""}
      </div>
    ` : ""}

    <div class="card">
      <div class="card-title">سجل حركات البقالة (للقراءة، والإلغاء بسبب فقط)</div>
      <div class="table-wrap desktop-table">
        <table class="ledger">
          <thead>
            <tr>
              <th>التاريخ</th><th>النوع</th><th>الفئة</th><th>الكمية</th><th>السعر</th>
              <th>المستحق</th><th>المقبوض</th><th>ملاحظة</th><th>الحالة</th><th>إجراء</th>
            </tr>
          </thead>
          <tbody>
            ${d.moves.map((mv) => `
              <tr class="${mv.voided ? "row-voided" : ""}">
                <td><span class="num">${esc(mv.move_date)}</span></td>
                <td>${esc(MOVE_LABELS[mv.type] || mv.type)}</td>
                <td>${esc(mv.label || "—")}</td>
                <td>${mv.qty ? fmt(mv.qty) : "—"}</td>
                <td>${mv.price_x100 ? esc(priceStr(mv.price_x100)) : "—"}</td>
                <td>${mv.amount_due ? fmt(mv.amount_due) : "—"}</td>
                <td>${mv.amount_paid ? fmt(mv.amount_paid) : "—"}</td>
                <td class="text-right">${esc(mv.note || "")} ${mv.void_reason ? `<small>(${esc(mv.void_reason)})</small>` : ""}</td>
                <td>${mv.voided ? `<span class="badge badge-red">ملغاة</span>` : (mv.locked ? `<span class="badge badge-grey">شهر مقفل</span>` : `<span class="badge badge-green">سارية</span>`)}</td>
                <td>
                  ${isAdmin() && !mv.voided && !mv.locked
                    ? `<button class="btn btn-sm btn-danger-outline" data-action="void-item" data-endpoint="/api/moves/${mv.id}/void">إلغاء</button>`
                    : "—"}
                </td>
              </tr>
            `).join("")}
            ${!d.moves.length ? `<tr><td colspan="10" style="color:var(--muted)">لا توجد حركات مسجلة بعد.</td></tr>` : ""}
          </tbody>
        </table>
      </div>
      <div class="mobile-cards">
        ${d.moves.map((mv) => `
          <div class="m-card" style="${mv.voided ? "opacity:0.6" : ""}">
            <div class="m-card-head">
              <span>${esc(MOVE_LABELS[mv.type] || mv.type)} · ${esc(mv.label || "مالي")}</span>
              <span class="num">${esc(mv.move_date)}</span>
            </div>
            <div class="m-kv">
              <div class="m-kv-item auto"><span>الكمية</span><span>${mv.qty ? fmt(mv.qty) : "—"}</span></div>
              <div class="m-kv-item auto"><span>المستحق/المقبوض</span><span>${fmt(mv.amount_due)} / ${fmt(mv.amount_paid)}</span></div>
            </div>
          </div>
        `).join("")}
      </div>
    </div>
  `;
}

/* ==================== المطبوعات والتسويات (5.3) ==================== */

function renderPrints() {
  const d = state.pageData || { prints: [], adjustments: [] };
  const months = state.boot?.months || [];
  const mid = activeMonthId();
  const curM = months.find((x) => x.id === mid);
  const editable = curM && curM.status === "open" && isAdmin();
  const denoms = (state.boot?.denominations || []).filter((x) => x.active);
  const defDate = defaultDateForMonth(curM);

  return `
    <div class="page-head">
      <div>
        <h1 class="page-title">المطبوعات والتسويات</h1>
        <p class="page-sub">تسجيل دفعات الطباعة (بوسم اختياري للراوتر) وتسويات الكروت (تجربة / هدية / تالف / مفقود)</p>
      </div>
      <select id="prints-month-select" style="width:auto;min-width:170px">
        ${months.map((mo) => `<option value="${mo.id}" ${mo.id === mid ? "selected" : ""}>${esc(mo.label)} (${mo.status === "open" ? "مفتوح" : "مقفل"})</option>`).join("")}
      </select>
    </div>

    ${editable ? `
      <div class="grid-2">
        <div class="card">
          <div class="card-title">إضافة دفعة طباعة</div>
          <form id="add-print-form">
            <div class="form-grid">
              <div>
                <label class="field-label">التاريخ</label>
                <input type="date" name="date" value="${esc(defDate)}" required>
              </div>
              <div>
                <label class="field-label">الفئة</label>
                <select name="denomination_id" required>
                  ${denoms.map((dm) => `<option value="${dm.id}">${esc(dm.label)}</option>`).join("")}
                </select>
              </div>
              <div>
                <label class="field-label">الكمية</label>
                <input type="number" min="1" step="1" name="qty" required>
              </div>
              <div>
                <label class="field-label">الوسم (اختياري)</label>
                <input type="text" name="label" placeholder="مثلاً: دفعة 2">
              </div>
            </div>
            <button type="submit" class="btn btn-primary btn-sm" style="margin-top:10px">تسجيل الدفعة</button>
          </form>
        </div>

        <div class="card">
          <div class="card-title">تسجيل تسوية (كروت خرجت بلا بيع)</div>
          <form id="add-adj-form">
            <div class="form-grid">
              <div>
                <label class="field-label">التاريخ</label>
                <input type="date" name="date" value="${esc(defDate)}" required>
              </div>
              <div>
                <label class="field-label">الفئة</label>
                <select name="denomination_id" required>
                  ${denoms.map((dm) => `<option value="${dm.id}">${esc(dm.label)}</option>`).join("")}
                </select>
              </div>
              <div>
                <label class="field-label">الكمية</label>
                <input type="number" min="1" step="1" name="qty" required>
              </div>
              <div>
                <label class="field-label">السبب</label>
                <select name="reason" required>
                  ${Object.entries(ADJ_LABELS).map(([k, v]) => `<option value="${k}">${esc(v)}</option>`).join("")}
                </select>
              </div>
              <div>
                <label class="field-label">ملاحظة</label>
                <input type="text" name="note" placeholder="تفاصيل اختيارية">
              </div>
            </div>
            <button type="submit" class="btn btn-primary btn-sm" style="margin-top:10px">تسجيل التسوية</button>
          </form>
        </div>
      </div>
    ` : ""}

    <div class="grid-2">
      <div class="card">
        <div class="card-title">دفعات الطباعة</div>
        <div class="table-wrap">
          <table class="ledger">
            <thead><tr><th>التاريخ</th><th>الفئة</th><th>الكمية</th><th>الوسم</th><th>الحالة</th><th>إجراء</th></tr></thead>
            <tbody>
              ${d.prints.map((p) => `
                <tr class="${p.voided ? "row-voided" : ""}">
                  <td><span class="num">${esc(p.batch_date)}</span></td>
                  <td>${esc(p.denom_label)}</td>
                  <td>${fmt(p.qty)}</td>
                  <td>${esc(p.label || "—")}</td>
                  <td>${p.voided ? `<span class="badge badge-red">ملغاة</span>` : `<span class="badge badge-green">سارية</span>`}</td>
                  <td>${editable && !p.voided ? `<button class="btn btn-sm btn-danger-outline" data-action="void-item" data-endpoint="/api/prints/${p.id}/void">إلغاء</button>` : "—"}</td>
                </tr>
              `).join("")}
              ${!d.prints.length ? `<tr><td colspan="6" style="color:var(--muted)">لا توجد دفعات طباعة في هذا الشهر.</td></tr>` : ""}
            </tbody>
          </table>
        </div>
      </div>

      <div class="card">
        <div class="card-title">التسويات</div>
        <div class="table-wrap">
          <table class="ledger">
            <thead><tr><th>التاريخ</th><th>الفئة</th><th>الكمية</th><th>السبب</th><th>الحالة</th><th>إجراء</th></tr></thead>
            <tbody>
              ${d.adjustments.map((a) => `
                <tr class="${a.voided ? "row-voided" : ""}">
                  <td><span class="num">${esc(a.adj_date)}</span></td>
                  <td>${esc(a.denom_label)}</td>
                  <td>${fmt(a.qty)}</td>
                  <td>${esc(ADJ_LABELS[a.reason] || a.reason)} ${a.note ? `<small>(${esc(a.note)})</small>` : ""}</td>
                  <td>${a.voided ? `<span class="badge badge-red">ملغاة</span>` : `<span class="badge badge-green">سارية</span>`}</td>
                  <td>${editable && !a.voided ? `<button class="btn btn-sm btn-danger-outline" data-action="void-item" data-endpoint="/api/adjustments/${a.id}/void">إلغاء</button>` : "—"}</td>
                </tr>
              `).join("")}
              ${!d.adjustments.length ? `<tr><td colspan="6" style="color:var(--muted)">لا توجد تسويات في هذا الشهر.</td></tr>` : ""}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  `;
}

/* ==================== المصروفات (5.4) ==================== */

function renderExpenses() {
  const d = state.pageData;
  if (!d) return "";
  const cats = (d.categories || []).filter((c) => c.active);
  const om = state.boot?.open_month;
  const ed = state.editingExpense;

  return `
    <div class="page-head">
      <div>
        <h1 class="page-title">المصروفات (المخروج) — <span class="num">${d.year}/${String(d.month).padStart(2, "0")}</span></h1>
        <p class="page-sub">كل المصروفات (شاملة المعدات والتوسعة) تُخصم من ربح شهر الاستحقاق</p>
      </div>
      <div class="btn-row">
        <form id="exp-filter-form" class="btn-row">
          <input type="number" name="year" value="${d.year}" min="2000" max="2200" style="width:92px">
          <input type="number" name="month" value="${d.month}" min="1" max="12" style="width:72px">
          <button type="submit" class="btn btn-sm">عرض</button>
        </form>
        <a class="btn" href="/api/export/expenses.csv?year=${d.year}&month=${d.month}">تصدير CSV</a>
      </div>
    </div>

    <div class="card">
      <div class="card-title">ملخص المصروفات حسب التصنيف مقارنة بمتوسط آخر 3 أشهر · الإجمالي: ${fmt(d.total)} ريال</div>
      <div class="grid-kpis">
        ${d.by_category.map((c) => `
          <div class="kpi-card">
            <div class="kpi-label">${esc(c.name)}</div>
            <div class="kpi-val">${fmt(c.amount)}</div>
            <div class="kpi-sub">متوسط 3 أشهر: ${fmt(c.avg3)}</div>
          </div>
        `).join("")}
      </div>
    </div>

    ${isAdmin() && om ? `
      <div class="card">
        <div class="card-title">
          <span>${ed ? "تعديل مصروف" : "إضافة مصروف جديد"}</span>
          ${ed ? `<button class="btn btn-sm" data-action="cancel-edit-exp">إلغاء التعديل</button>` : ""}
        </div>
        <form id="expense-form">
          <div class="form-grid">
            <div>
              <label class="field-label">تاريخ الدفع</label>
              <input type="date" name="paid_date" value="${esc(ed ? ed.paid_date : defaultDateForMonth(om))}" required>
            </div>
            <div>
              <label class="field-label">سنة الاستحقاق</label>
              <input type="number" min="2000" max="2200" name="due_year" value="${ed ? ed.due_year : d.year}" required>
            </div>
            <div>
              <label class="field-label">شهر الاستحقاق</label>
              <input type="number" min="1" max="12" name="due_month" value="${ed ? ed.due_month : d.month}" required>
            </div>
            <div>
              <label class="field-label">التصنيف</label>
              <select name="category_id" required>
                ${cats.map((c) => `<option value="${c.id}" ${ed && ed.category_id === c.id ? "selected" : ""}>${esc(c.name)}</option>`).join("")}
              </select>
            </div>
            <div>
              <label class="field-label">البيان</label>
              <input type="text" name="description" value="${esc(ed ? ed.description : "")}" required>
            </div>
            <div>
              <label class="field-label">المبلغ (ريال)</label>
              <input type="number" min="1" step="1" name="amount" value="${ed ? ed.amount : ""}" required>
            </div>
            <div>
              <label class="field-label">المستفيد</label>
              <input type="text" name="payee" value="${esc(ed ? (ed.payee || "") : "")}">
            </div>
            <div>
              <label class="field-label">ملاحظة</label>
              <input type="text" name="note" value="${esc(ed ? (ed.note || "") : "")}">
            </div>
          </div>
          <button type="submit" class="btn btn-primary btn-sm" style="margin-top:10px">${ed ? "حفظ التعديل" : "تسجيل المصروف"}</button>
        </form>
      </div>
    ` : ""}

    <div class="card">
      <div class="card-title">سجل المصروفات</div>
      <div class="table-wrap desktop-table">
        <table class="ledger">
          <thead>
            <tr><th>تاريخ الدفع</th><th>التصنيف</th><th>البيان</th><th>المبلغ</th><th>المستفيد</th><th>ملاحظة</th><th>الحالة</th><th>إجراء</th></tr>
          </thead>
          <tbody>
            ${d.rows.map((r) => {
              const mo = (state.boot?.months || []).find((x) => x.year === r.due_year && x.month === r.due_month);
              const locked = mo && mo.status === "closed";
              return `
                <tr class="${r.voided ? "row-voided" : ""}">
                  <td><span class="num">${esc(r.paid_date)}</span></td>
                  <td>${esc(r.category)}</td>
                  <td class="text-right">${esc(r.description)}</td>
                  <td>${fmt(r.amount)}</td>
                  <td>${esc(r.payee || "—")}</td>
                  <td class="text-right">${esc(r.note || "")} ${r.void_reason ? `<small>(${esc(r.void_reason)})</small>` : ""}</td>
                  <td>${r.voided ? `<span class="badge badge-red">ملغى</span>` : (locked ? `<span class="badge badge-grey">مقفل</span>` : `<span class="badge badge-green">ساري</span>`)}</td>
                  <td>
                    ${isAdmin() && !r.voided && !locked ? `
                      <div class="btn-row" style="justify-content:center">
                        <button class="btn btn-sm" data-action="edit-exp" data-id="${r.id}">تعديل</button>
                        <button class="btn btn-sm btn-danger-outline" data-action="void-item" data-endpoint="/api/expenses/${r.id}/void">إلغاء</button>
                      </div>
                    ` : "—"}
                  </td>
                </tr>
              `;
            }).join("")}
            ${!d.rows.length ? `<tr><td colspan="8" style="color:var(--muted)">لا توجد مصروفات لهذا الشهر.</td></tr>` : ""}
          </tbody>
        </table>
      </div>
      <div class="mobile-cards">
        ${d.rows.map((r) => `
          <div class="m-card" style="${r.voided ? "opacity:0.6" : ""}">
            <div class="m-card-head"><span>${esc(r.description)}</span><span>${fmt(r.amount)} ريال</span></div>
            <div class="m-kv">
              <div class="m-kv-item auto"><span>التصنيف</span><span>${esc(r.category)}</span></div>
              <div class="m-kv-item auto"><span>التاريخ</span><span class="num">${esc(r.paid_date)}</span></div>
            </div>
          </div>
        `).join("")}
      </div>
    </div>
  `;
}

/* ==================== الديون والشركاء (5.6) ==================== */

function renderDebtsPartners() {
  const d = state.pageData || { debts: [], partners: [] };
  const om = state.boot?.open_month;
  const defDate = defaultDateForMonth(om);

  return `
    <div class="page-head">
      <div>
        <h1 class="page-title">الديون والشركاء</h1>
        <p class="page-sub">دفعات الديون في الشهر المفتوح تدخل تلقائياً في «سداد ديون الشبكة» لورقة الشهر</p>
      </div>
      <a class="btn" href="/api/export/debts.csv">تصدير الديون CSV</a>
    </div>

    <div class="card">
      <div class="card-title">
        <span>ديون الشبكة</span>
        ${isAdmin() ? `<button class="btn btn-primary btn-sm" data-action="add-debt-modal">+ دين جديد</button>` : ""}
      </div>
      <div class="table-wrap desktop-table">
        <table class="ledger">
          <thead>
            <tr><th>الدائن</th><th>تاريخ الدين</th><th>الأصل</th><th>المسدَّد</th><th>المتبقي</th><th>الحالة</th><th>إجراءات</th></tr>
          </thead>
          <tbody>
            ${d.debts.map((db) => `
              <tr>
                <td class="text-right"><strong>${esc(db.creditor)}</strong> ${db.note ? `<div style="font-size:12px;color:var(--muted)">${esc(db.note)}</div>` : ""}</td>
                <td><span class="num">${esc(db.opened_date)}</span></td>
                <td class="cell-auto">${fmt(db.original_amount)}</td>
                <td class="cell-auto">${fmt(db.paid)}</td>
                <td class="${db.remaining > 0 ? "cell-yellow" : "cell-auto"}">${fmt(db.remaining)}</td>
                <td><span class="badge ${db.status === "open" ? "badge-yellow" : "badge-green"}">${esc(DEBT_STATUS_LABELS[db.status] || db.status)}</span></td>
                <td>
                  ${isAdmin() ? `
                    <div class="btn-row" style="justify-content:center">
                      ${db.status === "open" && om ? `<button class="btn btn-sm btn-primary" data-action="pay-debt-modal" data-id="${db.id}" data-rem="${db.remaining}">سداد دفعة</button>` : ""}
                      <button class="btn btn-sm" data-action="debt-status-modal" data-id="${db.id}" data-status="${esc(db.status)}">تغيير الحالة</button>
                    </div>
                  ` : "—"}
                </td>
              </tr>
              ${db.payments.length ? `
                <tr class="detail-row">
                  <td colspan="7">
                    <strong>دفعات السداد:</strong>
                    ${db.payments.map((p) => `
                      <span class="badge ${p.voided ? "badge-red" : "badge-grey"}" style="margin:2px">
                        <span class="num">${esc(p.pay_date)}</span>: ${fmt(p.amount)} ريال
                        ${p.voided ? `(ملغاة: ${esc(p.void_reason || "")})` : (isAdmin() ? `<button class="btn btn-sm" style="padding:0 5px" data-action="void-item" data-endpoint="/api/debt-payments/${p.id}/void">×</button>` : "")}
                      </span>
                    `).join("")}
                  </td>
                </tr>
              ` : ""}
            `).join("")}
            ${!d.debts.length ? `<tr><td colspan="7" style="color:var(--muted)">لا توجد ديون مسجلة.</td></tr>` : ""}
          </tbody>
        </table>
      </div>
      <div class="mobile-cards">
        ${d.debts.map((db) => `
          <div class="m-card">
            <div class="m-card-head"><span>${esc(db.creditor)}</span><span>المتبقي: ${fmt(db.remaining)}</span></div>
            <div class="m-kv">
              <div class="m-kv-item auto"><span>الأصل</span><span>${fmt(db.original_amount)}</span></div>
              <div class="m-kv-item auto"><span>الحالة</span><span>${esc(DEBT_STATUS_LABELS[db.status] || db.status)}</span></div>
            </div>
          </div>
        `).join("")}
      </div>
    </div>

    <div class="card">
      <div class="card-title">الشركاء</div>
      <div class="grid-kpis" style="margin-bottom:14px">
        ${d.partners.map((p) => `
          <div class="kpi-card">
            <div class="kpi-label">${esc(p.name)} (${p.active ? `<span class="num">${p.share_pct}%</span>` : "موقوف"})</div>
            <div class="kpi-val">الرصيد: ${fmt(p.balance)}</div>
            <div class="kpi-sub">
              توزيعات: ${fmt(p.distribution)} · سحوبات: ${fmt(p.withdrawal)}<br>
              نقدية: ${fmt(p.cash_in)} · عمل: ${fmt(p.work_in)}
            </div>
          </div>
        `).join("")}
      </div>

      ${isAdmin() && om && d.partners.length ? `
        <form id="partner-entry-form" style="margin-bottom:16px">
          <div class="form-grid">
            <div>
              <label class="field-label">الشريك</label>
              <select name="partner_id" required>
                ${d.partners.filter((p) => p.active).map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}
              </select>
            </div>
            <div>
              <label class="field-label">التاريخ</label>
              <input type="date" name="date" value="${esc(defDate)}" required>
            </div>
            <div>
              <label class="field-label">النوع</label>
              <select name="type" required>
                <option value="cash_in">مساهمة نقدية</option>
                <option value="work_in">مساهمة عمل</option>
                <option value="withdrawal">سحب</option>
              </select>
            </div>
            <div>
              <label class="field-label">المبلغ</label>
              <input type="number" min="1" step="1" name="amount" required>
            </div>
            <div>
              <label class="field-label">ملاحظة</label>
              <input type="text" name="note">
            </div>
            <div><button type="submit" class="btn btn-primary btn-sm">إضافة قيد</button></div>
          </div>
        </form>
      ` : ""}

      <div class="table-wrap">
        <table class="ledger">
          <thead><tr><th>الشريك</th><th>التاريخ</th><th>النوع</th><th>المبلغ</th><th>ملاحظة</th><th>الحالة</th><th>إجراء</th></tr></thead>
          <tbody>
            ${d.partners.flatMap((p) => p.entries.map((e) => `
              <tr class="${e.voided ? "row-voided" : ""}">
                <td>${esc(p.name)}</td>
                <td><span class="num">${esc(e.entry_date)}</span></td>
                <td>${esc(PARTNER_ENTRY_LABELS[e.type] || e.type)}</td>
                <td>${fmt(e.amount)}</td>
                <td class="text-right">${esc(e.note || "")}</td>
                <td>${e.voided ? `<span class="badge badge-red">ملغى</span>` : `<span class="badge badge-green">ساري</span>`}</td>
                <td>${isAdmin() && !e.voided && e.type !== "distribution" ? `<button class="btn btn-sm btn-danger-outline" data-action="void-item" data-endpoint="/api/partner-entries/${e.id}/void">إلغاء</button>` : "—"}</td>
              </tr>
            `)).join("") || `<tr><td colspan="7" style="color:var(--muted)">لا توجد قيود شركاء بعد.</td></tr>`}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

/* ==================== التقارير (5.7) ==================== */

function renderReports() {
  const d = state.pageData;
  if (!d) return "";
  const months = state.boot?.months || [];
  const rMid = state.reportMonthId || activeMonthId();

  return `
    <div class="page-head no-print">
      <div>
        <h1 class="page-title">التقارير والتصدير</h1>
        <p class="page-sub">تقارير الأشهر المقفلة تُقرأ من لقطتها المجمَّدة دون تأثر بتغير أسعار الأشهر اللاحقة</p>
      </div>
      <div class="btn-row">
        <button class="btn btn-primary" data-action="print-page">طباعة / حفظ PDF</button>
        <a class="btn" href="/api/export/months.csv">الأشهر CSV</a>
        <a class="btn" href="/api/export/denominations.csv">الفئات CSV</a>
        <a class="btn" href="/api/export/retailers.csv">البقايل CSV</a>
      </div>
    </div>

    <div class="tabs no-print">
      <button class="tab-btn ${state.reportsTab === "summary" ? "active" : ""}" data-action="rep-tab" data-tab="summary">ملخص الشهر للطباعة</button>
      <button class="tab-btn ${state.reportsTab === "months" ? "active" : ""}" data-action="rep-tab" data-tab="months">جدول الأشهر</button>
      <button class="tab-btn ${state.reportsTab === "denoms" ? "active" : ""}" data-action="rep-tab" data-tab="denoms">تحليل الفئات</button>
      <button class="tab-btn ${state.reportsTab === "aging" ? "active" : ""}" data-action="rep-tab" data-tab="aging">أعمار ديون البقايل</button>
      <button class="tab-btn ${state.reportsTab === "exp" ? "active" : ""}" data-action="rep-tab" data-tab="exp">المصروفات عبر الأشهر</button>
    </div>

    ${state.reportsTab === "summary" && d.report ? (() => {
      const rep = d.report;
      const sh = rep.sheet;
      const inc = sh.income;
      return `
        <div class="card">
          <div class="card-title">
            <span>${esc(rep.network)} — ملخص ${esc(rep.label)} (${sh.closed ? "مقفل" : "مفتوح"})</span>
            <select id="rep-month-select" class="no-print" style="width:auto">
              ${months.map((mo) => `<option value="${mo.id}" ${mo.id === rMid ? "selected" : ""}>${esc(mo.label)}</option>`).join("")}
            </select>
          </div>
          ${rep.close_note ? `<p><strong>ملاحظة الإقفال:</strong> ${esc(rep.close_note)}</p>` : ""}
          <div class="table-wrap" style="margin-bottom:14px">
            <table class="ledger">
              <thead>
                <tr><th>الفئة</th><th>أول الشهر</th><th>المطبوع</th><th>تسويات</th><th>المتاح</th><th>عندي</th><th>عند البقايل</th><th>المباع</th><th>السعر</th><th>المبلغ</th><th>فرق الجرد</th></tr>
              </thead>
              <tbody>
                ${sh.lines.map((ln) => `
                  <tr>
                    <td><strong>${esc(ln.label)}</strong></td>
                    <td>${fmt(ln.A)}</td><td>${fmt(ln.B)}</td><td>${fmt(ln.C)}</td><td>${fmt(ln.D)}</td>
                    <td>${fmt(ln.E)}</td><td>${fmt(ln.F)}</td><td>${fmt(ln.H)}</td>
                    <td>${esc(priceStr(ln.P))}</td><td>${fmt(ln.M)}</td>
                    <td class="${ln.variance ? "cell-red" : ""}">${fmt(ln.variance)}</td>
                  </tr>
                `).join("")}
                <tr class="row-total">
                  <td>الإجمالي</td><td>${fmt(sh.totals.A)}</td><td>${fmt(sh.totals.B)}</td><td>${fmt(sh.totals.C)}</td>
                  <td>${fmt(sh.totals.D)}</td><td>${fmt(sh.totals.E)}</td><td>${fmt(sh.totals.F)}</td>
                  <td>${fmt(sh.totals.H)}</td><td>—</td><td>${fmt(sh.totals.M)}</td><td>${fmt(sh.totals.variance)}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div class="grid-2">
            <div>
              <h4>قائمة الدخل وتوزيع الأرباح</h4>
              <table class="ledger income-table">
                <tbody>
                  <tr><td>مبيعات الكروت</td><td>${fmt(inc.sales)}</td></tr>
                  <tr><td>(+) إيرادات أخرى</td><td>${fmt(inc.other_revenue)}</td></tr>
                  <tr><td>(−) المخروج</td><td>${fmt(inc.expenses_total)}</td></tr>
                  <tr><td>(−) راتب الإدارة</td><td>${fmt(inc.mgmt_salary)}</td></tr>
                  <tr><td>(−) سداد ديون</td><td>${fmt(inc.debt_payment)}</td></tr>
                  <tr><td>(+/−) مُرحَّل من السابق</td><td>${fmt(inc.carry_in)}</td></tr>
                  <tr class="row-total"><td>القابل للتوزيع</td><td>${fmt(inc.distributable)}</td></tr>
                  <tr><td>حصة كل شريك (${fmt(inc.partners_n)})</td><td>${fmt(inc.share_each)}</td></tr>
                  <tr><td>المُرحَّل لبعد</td><td>${fmt(inc.carry_out)}</td></tr>
                </tbody>
              </table>
            </div>
            <div>
              <h4>المصروفات حسب التصنيف</h4>
              <table class="ledger">
                <thead><tr><th>التصنيف</th><th>المبلغ</th></tr></thead>
                <tbody>
                  ${Object.entries(rep.expenses_by_category).map(([k, v]) => `<tr><td class="text-right">${esc(k)}</td><td>${fmt(v)}</td></tr>`).join("") || `<tr><td colspan="2">لا توجد مصروفات</td></tr>`}
                </tbody>
              </table>
            </div>
          </div>
          <p style="margin-top:14px;font-size:12px;color:var(--muted)">تاريخ التقرير: <span class="num">${esc(rep.generated)}</span></p>
        </div>
      `;
    })() : ""}

    ${state.reportsTab === "months" ? `
      <div class="card">
        <div class="card-title">جدول الأشهر</div>
        <div class="table-wrap desktop-table">
          <table class="ledger">
            <thead><tr><th>الشهر</th><th>الحالة</th><th>المباع</th><th>المبلغ</th><th>المخروج</th><th>الراتب</th><th>القابل للتوزيع</th><th>حصة الشريك</th></tr></thead>
            <tbody>
              ${d.months.map((m) => `
                <tr>
                  <td class="text-right"><strong>${esc(m.label)}</strong></td>
                  <td>${m.status === "closed" ? (m.auto_closed ? "مقفل تلقائياً" : "مقفل") : "مفتوح"}</td>
                  <td>${fmt(m.sold)}</td><td>${fmt(m.revenue)}</td><td>${fmt(m.expenses)}</td>
                  <td>${fmt(m.mgmt_salary)}</td><td>${fmt(m.distributable)}</td><td>${fmt(m.share_each)}</td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
        <div class="mobile-cards">
          ${d.months.map((m) => `
            <div class="m-card">
              <div class="m-card-head"><span>${esc(m.label)}</span><span>${fmt(m.revenue)} ريال</span></div>
              <div class="m-kv">
                <div class="m-kv-item auto"><span>المباع</span><span>${fmt(m.sold)}</span></div>
                <div class="m-kv-item auto"><span>المخروج</span><span>${fmt(m.expenses)}</span></div>
                <div class="m-kv-item auto"><span>القابل للتوزيع</span><span>${fmt(m.distributable)}</span></div>
                <div class="m-kv-item auto"><span>الحصة</span><span>${fmt(m.share_each)}</span></div>
              </div>
            </div>
          `).join("")}
        </div>
      </div>
    ` : ""}

    ${state.reportsTab === "denoms" && d.denoms ? (() => {
      const cells = {};
      d.denoms.cells.forEach((c) => { cells[`${c.month_id}:${c.denomination_id}`] = c; });
      return `
        <div class="card">
          <div class="card-title">تحليل الفئات عبر الأشهر (المباع / المبلغ)</div>
          <div class="table-wrap">
            <table class="ledger">
              <thead>
                <tr><th>الشهر</th>${d.denoms.denominations.map((dm) => `<th>${esc(dm.label)}</th>`).join("")}</tr>
              </thead>
              <tbody>
                ${d.denoms.months.map((mo) => `
                  <tr>
                    <td class="text-right"><strong>${esc(mo.label)}</strong></td>
                    ${d.denoms.denominations.map((dm) => {
                      const c = cells[`${mo.id}:${dm.id}`];
                      return `<td>${c ? `${fmt(c.sold)} <div style="font-size:11px;color:var(--muted)">${fmt(c.amount)} ر</div>` : "—"}</td>`;
                    }).join("")}
                  </tr>
                `).join("")}
              </tbody>
            </table>
          </div>
        </div>
      `;
    })() : ""}

    ${state.reportsTab === "aging" ? `
      <div class="card">
        <div class="card-title">أعمار ديون البقايل</div>
        <div class="table-wrap">
          <table class="ledger">
            <thead><tr><th>البقالة</th><th>أيام منذ آخر محاسبة</th><th>آخر محاسبة</th><th>الكروت عندها</th><th>الدين المالي</th></tr></thead>
            <tbody>
              ${d.aging.map((r) => `
                <tr class="${r.stale ? "row-stale" : ""}">
                  <td class="text-right"><strong>${esc(r.name)}</strong></td>
                  <td class="${r.stale ? "cell-red" : ""}">${r.days_since !== null ? `${fmt(r.days_since)} يوم` : "—"}</td>
                  <td><span class="num">${esc(r.last_account_date || "—")}</span></td>
                  <td>${fmt(r.total_cards)}</td>
                  <td>${fmt(r.debt)}</td>
                </tr>
              `).join("") || `<tr><td colspan="5" style="color:var(--muted)">لا توجد ديون أو كروت عند البقايل.</td></tr>`}
            </tbody>
          </table>
        </div>
      </div>
    ` : ""}

    ${state.reportsTab === "exp" && d.exp ? (() => {
      const cats = d.exp.categories || [];
      const byYm = {};
      (d.exp.matrix || []).forEach((x) => {
        const k = `${x.year}-${String(x.month).padStart(2, "0")}`;
        byYm[k] = byYm[k] || {};
        byYm[k][x.category_id] = x.amount;
      });
      const yms = Object.keys(byYm).sort();
      return `
        <div class="card">
          <div class="card-title">المصروفات حسب التصنيف عبر الأشهر</div>
          <div class="table-wrap">
            <table class="ledger">
              <thead><tr><th>الشهر</th>${cats.map((c) => `<th>${esc(c.name)}</th>`).join("")}</tr></thead>
              <tbody>
                ${yms.map((ym) => `
                  <tr>
                    <td><span class="num">${esc(ym)}</span></td>
                    ${cats.map((c) => `<td>${fmt(byYm[ym][c.id] || 0)}</td>`).join("")}
                  </tr>
                `).join("") || `<tr><td colspan="${cats.length + 1}">لا توجد مصروفات مسجلة.</td></tr>`}
              </tbody>
            </table>
          </div>
        </div>
      `;
    })() : ""}
  `;
}

/* ==================== الإعدادات والنسخ وسجل التعديلات (5.8 & 8) ==================== */

function renderSettings() {
  const boot = state.boot || {};
  const d = state.pageData || { audit: [], users: [], backups: [] };
  const s = boot.settings || {};

  return `
    <div class="page-head">
      <div>
        <h1 class="page-title">الإعدادات وسجل التعديلات والنسخ الاحتياطي</h1>
        <p class="page-sub">إدارة الفئات والتصنيفات والشركاء والضوابط والمستخدمين والنسخ الاحتياطية</p>
      </div>
    </div>

    <div class="tabs">
      ${isAdmin() ? `
        <button class="tab-btn ${state.settingsTab === "general" ? "active" : ""}" data-action="set-tab" data-tab="general">الإعدادات العامة</button>
        <button class="tab-btn ${state.settingsTab === "lists" ? "active" : ""}" data-action="set-tab" data-tab="lists">الفئات والتصنيفات والشركاء</button>
        <button class="tab-btn ${state.settingsTab === "users" ? "active" : ""}" data-action="set-tab" data-tab="users">المستخدمون</button>
        <button class="tab-btn ${state.settingsTab === "backups" ? "active" : ""}" data-action="set-tab" data-tab="backups">النسخ الاحتياطي</button>
      ` : ""}
      <button class="tab-btn ${state.settingsTab === "audit" || !isAdmin() ? "active" : ""}" data-action="set-tab" data-tab="audit">سجل التعديلات (للقراءة)</button>
    </div>

    ${isAdmin() && state.settingsTab === "general" ? `
      <div class="card">
        <div class="card-title">إعدادات النظام والضوابط</div>
        <form id="settings-form">
          <div class="form-grid">
            <div><label class="field-label">اسم الشبكة</label><input name="network_name" value="${esc(s.network_name || "")}" required></div>
            <div><label class="field-label">راتب الإدارة المبدئي</label><input type="number" min="0" name="default_mgmt_salary" value="${esc(s.default_mgmt_salary || "0")}" required></div>
            <div>
              <label class="field-label">ترحيل العجز للشهر التالي</label>
              <select name="carry_deficit">
                <option value="1" ${s.carry_deficit === "1" ? "selected" : ""}>مفعَّل</option>
                <option value="0" ${s.carry_deficit === "0" ? "selected" : ""}>موقوف</option>
              </select>
            </div>
            <div><label class="field-label">نسبة تنبيه انحراف المباع (V7 %)</label><input type="number" min="1" name="v7_pct" value="${esc(s.v7_pct || "40")}" required></div>
            <div><label class="field-label">نسبة تأكيد تغيير السعر (V8 %)</label><input type="number" min="1" name="v8_pct" value="${esc(s.v8_pct || "10")}" required></div>
            <div><label class="field-label">حد أيام تأخر محاسبة البقالة (V12)</label><input type="number" min="1" name="stale_days" value="${esc(s.stale_days || "30")}" required></div>
            <div><label class="field-label">مدة حفظ النسخ التلقائية (أيام)</label><input type="number" min="1" name="backup_keep_days" value="${esc(s.backup_keep_days || "30")}" required></div>
          </div>
          <button type="submit" class="btn btn-primary btn-sm" style="margin-top:12px">حفظ الإعدادات</button>
        </form>
      </div>
    ` : ""}

    ${isAdmin() && state.settingsTab === "lists" ? `
      <div class="grid-2">
        <div class="card">
          <div class="card-title">الفئات</div>
          <form id="add-denom-form" class="form-grid" style="margin-bottom:12px">
            <div><label class="field-label">القيمة بالريال</label><input type="number" min="1" name="value" required></div>
            <div><label class="field-label">الاسم</label><input type="text" name="label" placeholder="مثلاً أبو5000" required></div>
            <div><button type="submit" class="btn btn-primary btn-sm">+ إضافة فئة</button></div>
          </form>
          <table class="ledger">
            <thead><tr><th>القيمة</th><th>الاسم</th><th>الحالة</th><th>إجراء</th></tr></thead>
            <tbody>
              ${(boot.denominations || []).map((dm) => `
                <tr>
                  <td>${fmt(dm.value_yer)}</td>
                  <td>${esc(dm.label)}</td>
                  <td>${dm.active ? `<span class="badge badge-green">نشطة</span>` : `<span class="badge badge-grey">موقوفة</span>`}</td>
                  <td>
                    <button class="btn btn-sm" data-action="toggle-denom" data-id="${dm.id}" data-active="${dm.active ? 0 : 1}" data-label="${esc(dm.label)}">
                      ${dm.active ? "إيقاف" : "تفعيل"}
                    </button>
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>

        <div class="card">
          <div class="card-title">تصنيفات المصروفات</div>
          <form id="add-cat-form" class="form-grid" style="margin-bottom:12px">
            <div><label class="field-label">اسم التصنيف</label><input type="text" name="name" required></div>
            <div><button type="submit" class="btn btn-primary btn-sm">+ إضافة تصنيف</button></div>
          </form>
          <table class="ledger">
            <thead><tr><th>التصنيف</th><th>الحالة</th><th>إجراء</th></tr></thead>
            <tbody>
              ${(boot.expense_categories || []).map((c) => `
                <tr>
                  <td class="text-right">${esc(c.name)}</td>
                  <td>${c.active ? `<span class="badge badge-green">نشط</span>` : `<span class="badge badge-grey">موقوف</span>`}</td>
                  <td>
                    <button class="btn btn-sm" data-action="toggle-cat" data-id="${c.id}" data-active="${c.active ? 0 : 1}" data-name="${esc(c.name)}">
                      ${c.active ? "إيقاف" : "تفعيل"}
                    </button>
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>

          <div class="card-title" style="margin-top:18px">الشركاء</div>
          <form id="add-partner-form" class="form-grid" style="margin-bottom:12px">
            <div><label class="field-label">اسم الشريك</label><input type="text" name="name" required></div>
            <div><button type="submit" class="btn btn-primary btn-sm">+ إضافة شريك</button></div>
          </form>
          <table class="ledger">
            <thead><tr><th>الشريك</th><th>النسبة</th><th>الحالة</th><th>إجراء</th></tr></thead>
            <tbody>
              ${(boot.partners || []).map((p) => `
                <tr>
                  <td class="text-right">${esc(p.name)}</td>
                  <td><span class="num">${p.share_pct}%</span></td>
                  <td>${p.active ? `<span class="badge badge-green">نشط</span>` : `<span class="badge badge-grey">موقوف</span>`}</td>
                  <td>
                    <button class="btn btn-sm" data-action="toggle-partner" data-id="${p.id}" data-active="${p.active ? 0 : 1}" data-name="${esc(p.name)}">
                      ${p.active ? "إيقاف" : "تفعيل"}
                    </button>
                  </td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        </div>
      </div>
    ` : ""}

    ${isAdmin() && state.settingsTab === "users" ? `
      <div class="card">
        <div class="card-title">إدارة المستخدمين والصلاحيات</div>
        <form id="add-user-form" class="form-grid" style="margin-bottom:14px">
          <div><label class="field-label">اسم المستخدم</label><input name="username" required></div>
          <div><label class="field-label">الاسم الظاهر</label><input name="name" required></div>
          <div>
            <label class="field-label">الدور</label>
            <select name="role"><option value="viewer">مشاهد (قراءة فقط)</option><option value="admin">مدير</option></select>
          </div>
          <div><label class="field-label">كلمة المرور (8+)</label><input name="password" type="password" minlength="8" required></div>
          <div><button type="submit" class="btn btn-primary btn-sm">+ إضافة مستخدم</button></div>
        </form>
        <table class="ledger">
          <thead><tr><th>المستخدم</th><th>الاسم</th><th>الدور</th><th>الحالة</th><th>إجراء</th></tr></thead>
          <tbody>
            ${d.users.map((u) => `
              <tr>
                <td><span class="num">${esc(u.username)}</span></td>
                <td>${esc(u.name)}</td>
                <td>${u.role === "admin" ? "مدير" : "مشاهد"}</td>
                <td>${u.active ? `<span class="badge badge-green">نشط</span>` : `<span class="badge badge-red">موقوف</span>`}</td>
                <td>
                  <div class="btn-row" style="justify-content:center">
                    <button class="btn btn-sm" data-action="reset-user-pw-modal" data-id="${u.id}" data-name="${esc(u.username)}">تعيين كلمة مرور</button>
                    <button class="btn btn-sm" data-action="toggle-user" data-id="${u.id}" data-active="${u.active ? 0 : 1}">
                      ${u.active ? "إيقاف" : "تفعيل"}
                    </button>
                  </div>
                </td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      </div>
    ` : ""}

    ${isAdmin() && state.settingsTab === "backups" ? `
      <div class="card">
        <div class="card-title">
          <span>النسخ الاحتياطي والاستعادة</span>
          <div class="btn-row">
            <button class="btn btn-primary btn-sm" data-action="create-backup">إنشاء نسخة احتياطية الآن</button>
            <a class="btn btn-sm" href="/api/backups/download">تنزيل نسخة كاملة (.db)</a>
          </div>
        </div>
        <form id="restore-upload-form" class="form-grid" style="margin-bottom:14px">
          <div>
            <label class="field-label">استعادة من ملف نسخة احتياطية (.db)</label>
            <input type="file" name="file" accept=".db" required>
          </div>
          <div>
            <button type="submit" class="btn btn-danger btn-sm">استعادة الملف المرفوع</button>
          </div>
        </form>
        <table class="ledger">
          <thead><tr><th>الملف</th><th>النوع</th><th>التاريخ</th><th>الحجم</th><th>إجراءات</th></tr></thead>
          <tbody>
            ${d.backups.map((b) => `
              <tr>
                <td class="text-right"><span class="num">${esc(b.filename)}</span></td>
                <td>${esc(b.tag)}</td>
                <td><span class="num">${esc(b.created_at)}</span></td>
                <td>${fmt(b.size)} بايت</td>
                <td>
                  <div class="btn-row" style="justify-content:center">
                    <a class="btn btn-sm" href="/api/backups/download?file=${encodeURIComponent(b.filename)}">تنزيل</a>
                    <button class="btn btn-sm btn-danger-outline" data-action="restore-server-backup" data-file="${esc(b.filename)}">استعادة</button>
                  </div>
                </td>
              </tr>
            `).join("") || `<tr><td colspan="5" style="color:var(--muted)">لا توجد نسخ محفوظة بعد.</td></tr>`}
          </tbody>
        </table>
      </div>
    ` : ""}

    ${(state.settingsTab === "audit" || !isAdmin()) ? `
      <div class="card">
        <div class="card-title">
          <span>سجل التعديلات (قراءة فقط)</span>
          <select id="audit-entity-filter" style="width:auto">
            <option value="">كل الكيانات</option>
            ${["setup", "month", "month_prices", "month_counts", "month_finance", "print_batch", "card_adjustment",
               "retailer", "retailer_move", "expense", "debt", "debt_payment", "partner", "partner_entry",
               "denomination", "settings", "user", "backup"].map((en) =>
              `<option value="${en}" ${state.auditEntity === en ? "selected" : ""}>${en}</option>`
            ).join("")}
          </select>
        </div>
        <div class="table-wrap desktop-table">
          <table class="ledger">
            <thead><tr><th>الوقت</th><th>المستخدم</th><th>الكيان</th><th>الإجراء</th><th>السبب</th><th>التفاصيل</th></tr></thead>
            <tbody>
              ${d.audit.map((a) => `
                <tr>
                  <td><span class="num">${esc(a.ts)}</span></td>
                  <td>${esc(a.username || "—")}</td>
                  <td><span class="num">${esc(a.entity)}#${esc(a.entity_id || "")}</span></td>
                  <td>${esc(a.action)}</td>
                  <td class="text-right">${esc(a.reason || "—")}</td>
                  <td class="text-right" style="max-width:340px;font-size:11px;word-break:break-word">
                    ${a.before ? `<div>قبل: ${esc(a.before)}</div>` : ""}
                    ${a.after ? `<div>بعد: ${esc(a.after)}</div>` : ""}
                  </td>
                </tr>
              `).join("") || `<tr><td colspan="6" style="color:var(--muted)">لا توجد قيود في السجل.</td></tr>`}
            </tbody>
          </table>
        </div>
        <div class="mobile-cards">
          ${d.audit.map((a) => `
            <div class="m-card">
              <div class="m-card-head"><span>${esc(a.entity)} (${esc(a.action)})</span><span class="num">${esc(a.ts)}</span></div>
              <div style="font-size:12px">المستخدم: ${esc(a.username || "—")} ${a.reason ? `· السبب: ${esc(a.reason)}` : ""}</div>
            </div>
          `).join("")}
        </div>
      </div>
    ` : ""}
  `;
}

/* ==================== النوافذ المنبثقة (Modals) ==================== */

function renderModal() {
  const m = state.modal;
  if (!m) return "";
  let title = "";
  let body = "";

  if (m.type === "void") {
    title = "تأكيد الإلغاء (مع حفظ الأثر في السجل)";
    body = `
      <form id="modal-void-form">
        <div style="margin-bottom:12px">
          <label class="field-label">سبب الإلغاء (إلزامي)</label>
          <input name="reason" required placeholder="اكتب سبب الإلغاء بوضوح">
        </div>
        <div class="btn-row">
          <button type="submit" class="btn btn-danger">تأكيد الإلغاء</button>
          <button type="button" class="btn" data-action="close-modal">تراجع</button>
        </div>
      </form>
    `;
  } else if (m.type === "close-month") {
    title = "إقفال الشهر";
    body = `
      <form id="modal-close-month-form">
        <p style="margin-top:0">بعد إقفال الشهر تُجمَّد أرقامه ولا يقبل أي تعديل إلا بإعادة فتحه من المدير بسبب.</p>
        ${m.needsNote ? `<div class="alert alert-red">توجد تنبيهات حمراء: كتابة سبب الإقفال إلزامية (V5/V6).</div>` : ""}
        <div style="margin-bottom:12px">
          <label class="field-label">ملاحظة / سبب الإقفال ${m.needsNote ? "(إلزامي)" : "(اختياري)"}</label>
          <input name="note" ${m.needsNote ? "required" : ""} placeholder="اكتب السبب أو الملاحظة">
        </div>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary">تأكيد إقفال الشهر</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  } else if (m.type === "reopen-month") {
    title = "إعادة فتح الشهر المقفل";
    body = `
      <form id="modal-reopen-month-form">
        <div style="margin-bottom:12px">
          <label class="field-label">سبب إعادة الفتح (إلزامي)</label>
          <input name="reason" required placeholder="مثال: تصحيح جرد أو قيد">
        </div>
        <div class="btn-row">
          <button type="submit" class="btn btn-danger">إعادة فتح الشهر</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  } else if (m.type === "open-next") {
    title = "فتح الشهر التالي";
    const last = (state.boot?.months || []).slice(-1)[0];
    let ny = last ? last.year : new Date().getFullYear();
    let nm = last ? last.month + 1 : 1;
    if (nm > 12) { ny += 1; nm = 1; }
    body = `
      <form id="modal-open-next-form">
        <p style="margin-top:0;color:var(--muted);font-size:13px">إذا تجاوزت شهراً فسيُنشأ الشهر الوسيط ويُقفل تلقائياً بأصفار (ما لم تكن عليه مصروفات مستحقة).</p>
        <div class="form-grid" style="margin-bottom:12px">
          <div><label class="field-label">السنة</label><input type="number" name="year" value="${ny}" required></div>
          <div><label class="field-label">الشهر</label><input type="number" name="month" min="1" max="12" value="${nm}" required></div>
        </div>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary">فتح الشهر</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  } else if (m.type === "retailer-form") {
    const r = m.retailer;
    const denoms = (state.boot?.denominations || []).filter((x) => x.active);
    title = r ? `تعديل البقالة: ${r.name}` : "إضافة بقالة جديدة";
    body = `
      <form id="modal-retailer-form">
        <div class="form-grid" style="margin-bottom:12px">
          <div><label class="field-label">اسم البقالة</label><input name="name" value="${esc(r ? r.name : "")}" required></div>
          <div><label class="field-label">الهاتف</label><input name="phone" value="${esc(r ? (r.phone || "") : "")}"></div>
          <div><label class="field-label">ملاحظة</label><input name="note" value="${esc(r ? (r.note || "") : "")}"></div>
          ${r ? `
            <div>
              <label class="field-label">الحالة</label>
              <select name="active">
                <option value="1" ${r.active ? "selected" : ""}>نشطة</option>
                <option value="0" ${!r.active ? "selected" : ""}>موقوفة</option>
              </select>
            </div>
          ` : ""}
        </div>
        <h4 style="margin:8px 0">الحصة المعتادة من كل فئة</h4>
        <div class="form-grid" style="margin-bottom:12px">
          ${denoms.map((dm) => `
            <div>
              <label class="field-label">${esc(dm.label)}</label>
              <input type="number" min="0" step="1" name="q_${dm.id}" value="${r ? (r.quota[dm.id] || 0) : 0}">
            </div>
          `).join("")}
        </div>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary">حفظ</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  } else if (m.type === "retailer-opening") {
    const denoms = (state.boot?.denominations || []).filter((x) => x.active);
    const om = state.boot?.open_month;
    title = "تسجيل رصيد أو دين افتتاحي للبقالة";
    body = `
      <form id="modal-retailer-opening-form">
        <div class="form-grid" style="margin-bottom:12px">
          <div><label class="field-label">التاريخ</label><input type="date" name="date" value="${esc(defaultDateForMonth(om))}" required></div>
          <div><label class="field-label">الدين الافتتاحي (ريال)</label><input type="number" min="0" step="1" name="debt" value="0"></div>
          <div><label class="field-label">ملاحظة</label><input type="text" name="note"></div>
        </div>
        ${m.canCards ? `
          <h4 style="margin:8px 0">الكروت الافتتاحية (متاحة في الشهر الأول فقط)</h4>
          <div class="form-grid" style="margin-bottom:12px">
            ${denoms.map((dm) => `<div><label class="field-label">${esc(dm.label)}</label><input type="number" min="0" step="1" name="op_q_${dm.id}" value="0"></div>`).join("")}
          </div>
        ` : `<p style="font-size:12px;color:var(--muted)">الكروت الافتتاحية تُسجَّل في الشهر الأول فقط. يمكنك هنا تسجيل دين مالي قديم فقط.</p>`}
        <div class="btn-row">
          <button type="submit" class="btn btn-primary">حفظ</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  } else if (m.type === "direct-sale") {
    const denoms = (state.boot?.denominations || []).filter((x) => x.active);
    const om = state.boot?.open_month;
    title = "بيع مباشر (تسليم ومحاسبة فورية)";
    body = `
      <form id="modal-direct-sale-form">
        <div class="form-grid" style="margin-bottom:12px">
          <div><label class="field-label">التاريخ</label><input type="date" name="date" value="${esc(defaultDateForMonth(om))}" required></div>
          <div><label class="field-label">المقبوض (اتركه فارغاً لكامل المبلغ)</label><input type="number" min="0" step="1" name="paid" placeholder="كامل المبلغ"></div>
          <div><label class="field-label">ملاحظة</label><input type="text" name="note"></div>
        </div>
        <div class="form-grid" style="margin-bottom:12px">
          ${denoms.map((dm) => `<div><label class="field-label">${esc(dm.label)}</label><input type="number" min="0" step="1" name="ds_${dm.id}" value="0"></div>`).join("")}
        </div>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary">حفظ البيع المباشر</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  } else if (m.type === "add-debt") {
    title = "إضافة دين على الشبكة";
    body = `
      <form id="modal-add-debt-form">
        <div class="form-grid" style="margin-bottom:12px">
          <div><label class="field-label">الدائن</label><input name="creditor" required></div>
          <div><label class="field-label">المبلغ</label><input type="number" min="1" step="1" name="amount" required></div>
          <div><label class="field-label">تاريخ الدين</label><input type="date" name="opened_date" value="${todayIso()}" required></div>
          <div><label class="field-label">ملاحظة</label><input name="note"></div>
        </div>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary">حفظ</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  } else if (m.type === "pay-debt") {
    title = "سداد دفعة من الدين";
    body = `
      <form id="modal-pay-debt-form">
        <div class="form-grid" style="margin-bottom:12px">
          <div><label class="field-label">التاريخ</label><input type="date" name="date" value="${esc(defaultDateForMonth(state.boot?.open_month))}" required></div>
          <div><label class="field-label">المبلغ (المتبقي: ${fmtPlain(m.rem)})</label><input type="number" min="1" max="${m.rem}" step="1" name="amount" value="${m.rem}" required></div>
          <div><label class="field-label">ملاحظة</label><input name="note"></div>
        </div>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary">سداد</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  } else if (m.type === "debt-status") {
    title = "تغيير حالة الدين";
    body = `
      <form id="modal-debt-status-form">
        <div class="form-grid" style="margin-bottom:12px">
          <div>
            <label class="field-label">الحالة الجديدة</label>
            <select name="status">
              <option value="open" ${m.status === "open" ? "selected" : ""}>مفتوح</option>
              <option value="settled" ${m.status === "settled" ? "selected" : ""}>مسدَّد (حسم قديم)</option>
              <option value="written_off" ${m.status === "written_off" ? "selected" : ""}>مُسقط</option>
            </select>
          </div>
          <div><label class="field-label">السبب (إلزامي)</label><input name="reason" required></div>
        </div>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary">حفظ</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  } else if (m.type === "change-own-pw") {
    title = "تغيير كلمة المرور";
    body = `
      <form id="modal-own-pw-form">
        <div style="margin-bottom:10px"><label class="field-label">كلمة المرور الحالية</label><input type="password" name="old_password" required></div>
        <div style="margin-bottom:10px"><label class="field-label">كلمة المرور الجديدة (8+ أحرف)</label><input type="password" minlength="8" name="new_password" required></div>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary">تحديث</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  } else if (m.type === "reset-user-pw") {
    title = `تعيين كلمة مرور للمستخدم: ${m.username}`;
    body = `
      <form id="modal-reset-user-pw-form">
        <div style="margin-bottom:12px"><label class="field-label">كلمة المرور المؤقتة (8+ أحرف)</label><input type="password" minlength="8" name="password" required></div>
        <div class="btn-row">
          <button type="submit" class="btn btn-primary">تعيين</button>
          <button type="button" class="btn" data-action="close-modal">إلغاء</button>
        </div>
      </form>
    `;
  }

  return `
    <div class="modal-backdrop" data-action="backdrop-close">
      <div class="modal" role="dialog" aria-modal="true">
        <div class="modal-head">
          <h3 class="modal-title">${esc(title)}</h3>
          <button class="btn btn-sm" data-action="close-modal">×</button>
        </div>
        ${body}
      </div>
    </div>
  `;
}

/* ==================== الإطار الرئيسي والرسم ==================== */

function renderShell() {
  const navItems = [
    ["dashboard", "لوحة الشهر"],
    ["sheet", "ورقة الشهر"],
    ["retailers", "كشف البقايل"],
    ["prints", "المطبوعات والتسويات"],
    ["expenses", "المصروفات"],
    ["debts", "الديون والشركاء"],
    ["reports", "التقارير"],
    ["settings", isAdmin() ? "الإعدادات والسجل والنسخ" : "سجل التعديلات"],
  ];

  let mainHtml = "";
  if (state.pageError) {
    mainHtml = `<div class="alert alert-red">${esc(state.pageError)}</div>`;
  } else if (state.route === "dashboard") {
    mainHtml = renderDashboard();
  } else if (state.route === "sheet") {
    mainHtml = renderMonthSheet();
  } else if (state.route === "retailers") {
    mainHtml = renderRetailers();
  } else if (state.route === "retailer") {
    mainHtml = renderRetailerDetail();
  } else if (state.route === "prints") {
    mainHtml = renderPrints();
  } else if (state.route === "expenses") {
    mainHtml = renderExpenses();
  } else if (state.route === "debts") {
    mainHtml = renderDebtsPartners();
  } else if (state.route === "reports") {
    mainHtml = renderReports();
  } else if (state.route === "settings") {
    mainHtml = renderSettings();
  }

  const om = state.boot?.open_month;
  return `
    <div class="shell">
      ${state.sidebarOpen ? `<div class="sidebar-backdrop" data-action="toggle-sidebar"></div>` : ""}
      <aside class="sidebar no-print ${state.sidebarOpen ? "open" : ""}">
        <div class="brand">
          <div class="brand-title">${esc(state.networkName)}</div>
          <div class="brand-sub">نظام حسابات الشبكة</div>
        </div>
        <nav class="nav-list">
          ${navItems.map(([key, label]) => `
            <button class="nav-btn ${state.route === key || (state.route === "retailer" && key === "retailers") ? "active" : ""}"
              data-action="nav" data-route="${key}">${esc(label)}</button>
          `).join("")}
        </nav>
        <div class="sidebar-footer">
          <div>${esc(state.user.name)} (${state.user.role === "admin" ? "مدير" : "مشاهد"})</div>
          <div class="btn-row" style="margin-top:8px">
            <button class="btn btn-sm" data-action="own-pw-modal">كلمة المرور</button>
            <button class="btn btn-sm" data-action="logout">خروج</button>
          </div>
        </div>
      </aside>
      <div class="main-area">
        <header class="topbar no-print">
          <div class="topbar-right">
            <button class="btn btn-sm menu-toggle" data-action="toggle-sidebar">القائمة</button>
            <strong>${esc(state.networkName)}</strong>
            ${om ? `<span class="badge badge-green">الشهر المفتوح: ${esc(om.label)}</span>` : `<span class="badge badge-yellow">لا يوجد شهر مفتوح</span>`}
          </div>
          <div class="topbar-left">
            ${!isAdmin() ? `<span class="badge badge-grey">وضع القراءة فقط (شريك)</span>` : ""}
          </div>
        </header>
        <main class="content">
          ${mainHtml}
        </main>
      </div>
    </div>
  `;
}

function render() {
  const appEl = document.getElementById("app");
  const modalRoot = document.getElementById("modal-root");
  if (!appEl) return;

  if (state.loading) {
    appEl.innerHTML = `<div class="boot-screen">جاري التحميل...</div>`;
    modalRoot.innerHTML = "";
    return;
  }
  if (!state.user) {
    appEl.innerHTML = renderLogin();
    modalRoot.innerHTML = "";
    return;
  }
  if (state.user.must_change) {
    appEl.innerHTML = renderMustChangePassword();
    modalRoot.innerHTML = "";
    return;
  }
  if (state.setupRequired) {
    appEl.innerHTML = renderSetupWizard();
    modalRoot.innerHTML = "";
    return;
  }
  appEl.innerHTML = renderShell();
  modalRoot.innerHTML = renderModal();
}

/* ==================== معالجة الأحداث ==================== */

function showWarnings(warnings) {
  (warnings || []).forEach((w) => toast(w, "err"));
}

function updateSettlePreview() {
  const form = document.getElementById("ret-settle-form");
  if (!form) return;
  let totalDue = 0;
  form.querySelectorAll(".settle-qty").forEach((inp) => {
    const qty = Number(inp.value || 0);
    const px = inp.dataset.px ? Number(inp.dataset.px) : null;
    const due = px !== null && qty > 0 ? Math.floor((qty * px + 50) / 100) : 0;
    totalDue += due;
    const cell = form.querySelector(`[data-due-for="${inp.dataset.did}"]`);
    if (cell) cell.textContent = fmtPlain(due);
  });
  const dueEl = document.getElementById("settle-total-due");
  const paidEl = document.getElementById("settle-paid");
  const debtEl = document.getElementById("settle-new-debt");
  if (dueEl) dueEl.value = fmtPlain(totalDue);
  if (paidEl && paidEl.dataset.auto === "1") {
    paidEl.value = String(totalDue);
  }
  if (debtEl && paidEl) {
    const base = Number(debtEl.dataset.baseDebt || 0);
    const paid = Number(paidEl.value || 0);
    debtEl.value = fmtPlain(base + totalDue - paid);
  }
}

document.addEventListener("input", (ev) => {
  const t = ev.target;
  if (t.classList && t.classList.contains("settle-qty")) {
    updateSettlePreview();
  } else if (t.id === "settle-paid") {
    t.dataset.auto = "0";
    updateSettlePreview();
  } else if (t.id === "ret-search") {
    state.retailerSearch = t.value;
    const pos = t.selectionStart;
    render();
    const again = document.getElementById("ret-search");
    if (again) {
      again.focus();
      again.setSelectionRange(pos, pos);
    }
  }
});

document.addEventListener("change", async (ev) => {
  const t = ev.target;
  if (t.id === "sheet-month-select" || t.id === "prints-month-select") {
    state.selectedMonthId = Number(t.value);
    await loadCurrentRoute();
    render();
  } else if (t.id === "rep-month-select") {
    state.reportMonthId = Number(t.value);
    await loadCurrentRoute();
    render();
  } else if (t.id === "ret-sort") {
    state.retailerSort = t.value;
    render();
  } else if (t.id === "ret-month-filter") {
    state.retailerFilterMonthId = t.value;
    await loadCurrentRoute();
    render();
  } else if (t.id === "audit-entity-filter") {
    state.auditEntity = t.value;
    await loadCurrentRoute();
    render();
  }
});

document.addEventListener("click", async (ev) => {
  const target = ev.target.closest("[data-action]");
  if (!target) return;
  const act = target.dataset.action;

  if (act === "backdrop-close" && ev.target !== target) return;

  try {
    if (act === "toggle-sidebar") {
      state.sidebarOpen = !state.sidebarOpen;
      render();
    } else if (act === "logout") {
      await api("POST", "/api/logout");
      state.user = null;
      state.boot = null;
      state.modal = null;
      render();
    } else if (act === "nav") {
      await navigate(target.dataset.route);
    } else if (act === "open-retailer") {
      state.replenishOffer = null;
      await navigate("retailer", { retailerId: Number(target.dataset.id), retailerTab: "settle" });
    } else if (act === "ret-tab") {
      state.retailerTab = target.dataset.tab;
      render();
    } else if (act === "rep-tab") {
      state.reportsTab = target.dataset.tab;
      render();
    } else if (act === "set-tab") {
      state.settingsTab = target.dataset.tab;
      render();
    } else if (act === "toggle-adj") {
      state.showAdjCol = !state.showAdjCol;
      render();
    } else if (act === "toggle-line-detail") {
      const id = Number(target.dataset.id);
      state.expandedLineIds[id] = !state.expandedLineIds[id];
      render();
    } else if (act === "open-print-report") {
      state.reportMonthId = Number(target.dataset.id);
      state.reportsTab = "summary";
      await navigate("reports");
    } else if (act === "print-page") {
      window.print();
    } else if (act === "close-modal" || act === "backdrop-close") {
      state.modal = null;
      render();
    } else if (act === "void-item") {
      state.modal = { type: "void", endpoint: target.dataset.endpoint };
      render();
    } else if (act === "close-month-modal") {
      state.modal = { type: "close-month", monthId: Number(target.dataset.id), needsNote: !!state.pageData?.sheet?.needs_note };
      render();
    } else if (act === "reopen-month-modal") {
      state.modal = { type: "reopen-month", monthId: Number(target.dataset.id) };
      render();
    } else if (act === "open-next-modal") {
      state.modal = { type: "open-next" };
      render();
    } else if (act === "new-retailer-modal") {
      state.modal = { type: "retailer-form", retailer: null };
      render();
    } else if (act === "edit-retailer-modal") {
      state.modal = { type: "retailer-form", retailer: state.pageData.retailer };
      render();
    } else if (act === "retailer-opening-modal") {
      state.modal = { type: "retailer-opening", canCards: !!state.pageData.can_opening_cards };
      render();
    } else if (act === "direct-sale-modal") {
      state.modal = { type: "direct-sale" };
      render();
    } else if (act === "dismiss-replenish") {
      state.replenishOffer = null;
      render();
    } else if (act === "fill-quota-deliver") {
      document.querySelectorAll(".deliv-input").forEach((inp) => {
        inp.value = inp.dataset.suggest || "0";
      });
    } else if (act === "edit-exp") {
      const id = Number(target.dataset.id);
      state.editingExpense = (state.pageData?.rows || []).find((x) => x.id === id) || null;
      render();
    } else if (act === "cancel-edit-exp") {
      state.editingExpense = null;
      render();
    } else if (act === "add-debt-modal") {
      state.modal = { type: "add-debt" };
      render();
    } else if (act === "pay-debt-modal") {
      state.modal = { type: "pay-debt", debtId: Number(target.dataset.id), rem: Number(target.dataset.rem) };
      render();
    } else if (act === "debt-status-modal") {
      state.modal = { type: "debt-status", debtId: Number(target.dataset.id), status: target.dataset.status };
      render();
    } else if (act === "own-pw-modal") {
      state.modal = { type: "change-own-pw" };
      render();
    } else if (act === "reset-user-pw-modal") {
      state.modal = { type: "reset-user-pw", userId: Number(target.dataset.id), username: target.dataset.name };
      render();
    } else if (act === "toggle-denom") {
      await api("PUT", `/api/denominations/${target.dataset.id}`, {
        label: target.dataset.label,
        active: Number(target.dataset.active) === 1,
      });
      await loadBootstrap();
      await loadCurrentRoute();
      toast("تم تحديث الفئة");
      render();
    } else if (act === "toggle-cat") {
      await api("PUT", `/api/expense-categories/${target.dataset.id}`, {
        name: target.dataset.name,
        active: Number(target.dataset.active) === 1,
      });
      await loadBootstrap();
      await loadCurrentRoute();
      toast("تم تحديث التصنيف");
      render();
    } else if (act === "toggle-partner") {
      await api("PUT", `/api/partners/${target.dataset.id}`, {
        name: target.dataset.name,
        active: Number(target.dataset.active) === 1,
      });
      await loadBootstrap();
      await loadCurrentRoute();
      toast("تم تحديث الشريك");
      render();
    } else if (act === "toggle-user") {
      await api("PUT", `/api/users/${target.dataset.id}`, { active: Number(target.dataset.active) === 1 });
      await loadCurrentRoute();
      toast("تم تحديث المستخدم");
      render();
    } else if (act === "create-backup") {
      const info = await api("POST", "/api/backups");
      await loadCurrentRoute();
      toast(`تم إنشاء النسخة: ${info.filename}`);
      render();
    } else if (act === "restore-server-backup") {
      if (!window.confirm(`هل أنت متأكد من استعادة النسخة ${target.dataset.file}؟ سيتم أخذ نسخة أمان قبل الاستعادة.`)) return;
      await api("POST", "/api/backups/restore", { filename: target.dataset.file });
      toast("تمت استعادة قاعدة البيانات بنجاح");
      await initApp();
    }
  } catch (err) {
    toast(err.message, "err");
  }
});

document.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const form = ev.target;
  const fd = new FormData(form);

  try {
    if (form.id === "login-form") {
      const res = await api("POST", "/api/login", {
        username: fd.get("username"),
        password: fd.get("password"),
      });
      state.user = res.user;
      state.setupRequired = res.setup_required;
      state.networkName = res.network_name;
      if (!state.user.must_change) {
        await loadBootstrap();
        if (!state.setupRequired) await loadCurrentRoute();
      }
      render();
    } else if (form.id === "must-change-form") {
      if (fd.get("new_password") !== fd.get("confirm_password")) {
        throw new Error("كلمتا المرور غير متطابقتين");
      }
      await api("POST", "/api/me/password", {
        old_password: fd.get("old_password"),
        new_password: fd.get("new_password"),
      });
      state.user.must_change = 0;
      await loadBootstrap();
      if (!state.setupRequired) await loadCurrentRoute();
      toast("تم تحديث كلمة المرور");
      render();
    } else if (form.id === "setup-form") {
      const hand = {};
      const prices = {};
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("hand_")) hand[k.slice(5)] = Number(v || 0);
        if (k.startsWith("price_") && String(v).trim() !== "") prices[k.slice(6)] = v;
      }
      await api("POST", "/api/setup", {
        year: Number(fd.get("year")),
        month: Number(fd.get("month")),
        as_of: fd.get("as_of"),
        hand,
        prices,
      });
      await loadBootstrap();
      state.route = "dashboard";
      await loadCurrentRoute();
      toast("تم تهيئة النظام وفتح الشهر الأول");
      render();
    } else if (form.id === "prices-form") {
      const prices = {};
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("price_")) prices[k.slice(6)] = String(v).trim();
      }
      const mid = activeMonthId();
      try {
        await api("PUT", `/api/months/${mid}/prices`, { prices, confirm: false });
      } catch (err) {
        if (err.code === "needs_confirm") {
          if (!window.confirm(`${err.message}\nهل تريد تأكيد تغيير الأسعار؟`)) return;
          await api("PUT", `/api/months/${mid}/prices`, { prices, confirm: true });
        } else {
          throw err;
        }
      }
      await loadCurrentRoute();
      toast("تم حفظ الأسعار");
      render();
    } else if (form.id === "counts-form") {
      const counts = {};
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("count_")) counts[k.slice(6)] = String(v).trim();
      }
      await api("PUT", `/api/months/${activeMonthId()}/counts`, { counts });
      await loadCurrentRoute();
      toast("تم حفظ الجرد");
      render();
    } else if (form.id === "opening-edit-form") {
      const hand = {};
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("op_")) hand[k.slice(3)] = Number(v || 0);
      }
      await api("PUT", "/api/opening", { hand });
      await loadCurrentRoute();
      toast("تم تحديث الجرد الافتتاحي");
      render();
    } else if (form.id === "finance-form") {
      await api("PUT", `/api/months/${activeMonthId()}/finance`, {
        mgmt_salary: Number(fd.get("mgmt_salary") || 0),
        other_revenue: Number(fd.get("other_revenue") || 0),
        cutoff_date: fd.get("cutoff_date"),
        note: fd.get("note"),
      });
      await loadBootstrap();
      await loadCurrentRoute();
      toast("تم حفظ البيانات المالية");
      render();
    } else if (form.id === "modal-close-month-form") {
      await api("POST", `/api/months/${state.modal.monthId}/close`, { note: fd.get("note") });
      state.modal = null;
      await loadBootstrap();
      await loadCurrentRoute();
      toast("تم إقفال الشهر وحفظ نسخة CSV تلقائياً");
      render();
    } else if (form.id === "modal-reopen-month-form") {
      await api("POST", `/api/months/${state.modal.monthId}/reopen`, { reason: fd.get("reason") });
      state.modal = null;
      await loadBootstrap();
      await loadCurrentRoute();
      toast("تمت إعادة فتح الشهر");
      render();
    } else if (form.id === "modal-open-next-form") {
      const res = await api("POST", "/api/months/open-next", {
        year: Number(fd.get("year")),
        month: Number(fd.get("month")),
      });
      state.modal = null;
      state.selectedMonthId = res.month_id;
      await loadBootstrap();
      await loadCurrentRoute();
      toast(res.auto_closed?.length ? `تم فتح الشهر وإقفال ${res.auto_closed.length} شهر وسيط تلقائياً` : "تم فتح الشهر التالي");
      render();
    } else if (form.id === "modal-retailer-form") {
      const quota = {};
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("q_")) quota[k.slice(2)] = Number(v || 0);
      }
      const payload = {
        name: fd.get("name"),
        phone: fd.get("phone"),
        note: fd.get("note"),
        quota,
      };
      if (state.modal.retailer) {
        payload.active = fd.get("active") === "1";
        await api("PUT", `/api/retailers/${state.modal.retailer.id}`, payload);
        toast("تم تحديث بيانات البقالة");
      } else {
        await api("POST", "/api/retailers", payload);
        toast("تمت إضافة البقالة");
      }
      state.modal = null;
      await loadCurrentRoute();
      render();
    } else if (form.id === "modal-retailer-opening-form") {
      const items = [];
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("op_q_") && Number(v) > 0) {
          items.push({ denomination_id: Number(k.slice(5)), qty: Number(v) });
        }
      }
      const res = await api("POST", `/api/retailers/${state.retailerId}/opening`, {
        date: fd.get("date"),
        items,
        debt: Number(fd.get("debt") || 0),
        note: fd.get("note"),
      });
      state.modal = null;
      showWarnings(res.warnings);
      await loadCurrentRoute();
      toast("تم تسجيل الرصيد الافتتاحي");
      render();
    } else if (form.id === "modal-direct-sale-form") {
      const items = [];
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("ds_") && Number(v) > 0) {
          items.push({ denomination_id: Number(k.slice(3)), qty: Number(v) });
        }
      }
      const paidRaw = String(fd.get("paid") || "").trim();
      const res = await api("POST", "/api/direct-sale", {
        date: fd.get("date"),
        items,
        paid: paidRaw === "" ? null : Number(paidRaw),
        note: fd.get("note"),
      });
      state.modal = null;
      showWarnings(res.warnings);
      await loadCurrentRoute();
      toast(`تم البيع المباشر (${fmtPlain(res.due)} ريال)`);
      render();
    } else if (form.id === "ret-settle-form") {
      const items = [];
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("settle_") && Number(v) > 0) {
          items.push({ denomination_id: Number(k.slice(7)), qty: Number(v) });
        }
      }
      const paidRaw = String(fd.get("paid") || "").trim();
      const res = await api("POST", `/api/retailers/${state.retailerId}/settle`, {
        date: fd.get("date"),
        items,
        paid: paidRaw === "" ? null : Number(paidRaw),
        note: fd.get("note"),
      });
      showWarnings(res.warnings);
      state.replenishOffer = { date: fd.get("date"), due: res.due, paid: res.paid, debt: res.debt };
      await loadCurrentRoute();
      toast("تم حفظ المحاسبة");
      render();
    } else if (form.id === "replenish-form") {
      const items = [];
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("rep_") && Number(v) > 0) {
          items.push({ denomination_id: Number(k.slice(4)), qty: Number(v) });
        }
      }
      if (items.length) {
        const res = await api("POST", `/api/retailers/${state.retailerId}/deliver`, {
          date: fd.get("date"),
          items,
          note: "تسليم تكملة بعد المحاسبة",
        });
        showWarnings(res.warnings);
        toast("تم تسليم التكملة");
      }
      state.replenishOffer = null;
      await loadCurrentRoute();
      render();
    } else if (form.id === "ret-deliver-form") {
      const items = [];
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("del_") && Number(v) > 0) items.push({ denomination_id: Number(k.slice(4)), qty: Number(v) });
      }
      const res = await api("POST", `/api/retailers/${state.retailerId}/deliver`, {
        date: fd.get("date"),
        items,
        note: fd.get("note"),
      });
      showWarnings(res.warnings);
      await loadCurrentRoute();
      toast("تم تسجيل التسليم");
      render();
    } else if (form.id === "ret-return-form") {
      const items = [];
      for (const [k, v] of fd.entries()) {
        if (k.startsWith("ret_") && Number(v) > 0) items.push({ denomination_id: Number(k.slice(4)), qty: Number(v) });
      }
      const res = await api("POST", `/api/retailers/${state.retailerId}/return`, {
        date: fd.get("date"),
        items,
        note: fd.get("note"),
      });
      showWarnings(res.warnings);
      await loadCurrentRoute();
      toast("تم تسجيل الترجيع");
      render();
    } else if (form.id === "ret-payment-form") {
      const res = await api("POST", `/api/retailers/${state.retailerId}/payment`, {
        date: fd.get("date"),
        amount: Number(fd.get("amount")),
        note: fd.get("note"),
      });
      showWarnings(res.warnings);
      await loadCurrentRoute();
      toast("تم تسجيل الدفعة المالية");
      render();
    } else if (form.id === "modal-void-form") {
      await api("POST", state.modal.endpoint, { reason: fd.get("reason") });
      state.modal = null;
      await loadCurrentRoute();
      toast("تم الإلغاء وحفظ الأثر في السجل");
      render();
    } else if (form.id === "add-print-form") {
      const res = await api("POST", "/api/prints", {
        date: fd.get("date"),
        denomination_id: Number(fd.get("denomination_id")),
        qty: Number(fd.get("qty")),
        label: fd.get("label"),
      });
      showWarnings(res.warnings);
      await loadCurrentRoute();
      toast("تم تسجيل دفعة الطباعة");
      render();
    } else if (form.id === "add-adj-form") {
      const res = await api("POST", "/api/adjustments", {
        date: fd.get("date"),
        denomination_id: Number(fd.get("denomination_id")),
        qty: Number(fd.get("qty")),
        reason: fd.get("reason"),
        note: fd.get("note"),
      });
      showWarnings(res.warnings);
      await loadCurrentRoute();
      toast("تم تسجيل التسوية");
      render();
    } else if (form.id === "exp-filter-form") {
      state.expFilterYear = Number(fd.get("year"));
      state.expFilterMonth = Number(fd.get("month"));
      await loadCurrentRoute();
      render();
    } else if (form.id === "expense-form") {
      const payload = {
        paid_date: fd.get("paid_date"),
        due_year: Number(fd.get("due_year")),
        due_month: Number(fd.get("due_month")),
        category_id: Number(fd.get("category_id")),
        description: fd.get("description"),
        amount: Number(fd.get("amount")),
        payee: fd.get("payee"),
        note: fd.get("note"),
      };
      let res;
      if (state.editingExpense) {
        res = await api("PUT", `/api/expenses/${state.editingExpense.id}`, payload);
        state.editingExpense = null;
        toast("تم تعديل المصروف");
      } else {
        res = await api("POST", "/api/expenses", payload);
        toast("تم تسجيل المصروف");
      }
      showWarnings(res.warnings);
      await loadCurrentRoute();
      render();
    } else if (form.id === "modal-add-debt-form") {
      await api("POST", "/api/debts", {
        creditor: fd.get("creditor"),
        amount: Number(fd.get("amount")),
        opened_date: fd.get("opened_date"),
        note: fd.get("note"),
      });
      state.modal = null;
      await loadCurrentRoute();
      toast("تمت إضافة الدين");
      render();
    } else if (form.id === "modal-pay-debt-form") {
      const res = await api("POST", `/api/debts/${state.modal.debtId}/pay`, {
        date: fd.get("date"),
        amount: Number(fd.get("amount")),
        note: fd.get("note"),
      });
      state.modal = null;
      showWarnings(res.warnings);
      await loadCurrentRoute();
      toast("تم تسجيل سداد الدين");
      render();
    } else if (form.id === "modal-debt-status-form") {
      await api("POST", `/api/debts/${state.modal.debtId}/status`, {
        status: fd.get("status"),
        reason: fd.get("reason"),
      });
      state.modal = null;
      await loadCurrentRoute();
      toast("تم تحديث حالة الدين");
      render();
    } else if (form.id === "partner-entry-form") {
      const res = await api("POST", `/api/partners/${fd.get("partner_id")}/entries`, {
        date: fd.get("date"),
        type: fd.get("type"),
        amount: Number(fd.get("amount")),
        note: fd.get("note"),
      });
      showWarnings(res.warnings);
      await loadCurrentRoute();
      toast("تم تسجيل قيد الشريك");
      render();
    } else if (form.id === "settings-form") {
      const payload = {};
      for (const [k, v] of fd.entries()) payload[k] = v;
      await api("PUT", "/api/settings", payload);
      await loadBootstrap();
      toast("تم حفظ الإعدادات");
      render();
    } else if (form.id === "add-denom-form") {
      await api("POST", "/api/denominations", { value: Number(fd.get("value")), label: fd.get("label") });
      await loadBootstrap();
      await loadCurrentRoute();
      toast("تمت إضافة الفئة");
      render();
    } else if (form.id === "add-cat-form") {
      await api("POST", "/api/expense-categories", { name: fd.get("name") });
      await loadBootstrap();
      await loadCurrentRoute();
      toast("تمت إضافة التصنيف");
      render();
    } else if (form.id === "add-partner-form") {
      await api("POST", "/api/partners", { name: fd.get("name") });
      await loadBootstrap();
      await loadCurrentRoute();
      toast("تمت إضافة الشريك");
      render();
    } else if (form.id === "add-user-form") {
      await api("POST", "/api/users", {
        username: fd.get("username"),
        name: fd.get("name"),
        role: fd.get("role"),
        password: fd.get("password"),
      });
      await loadCurrentRoute();
      toast("تم إنشاء المستخدم");
      render();
    } else if (form.id === "modal-own-pw-form") {
      await api("POST", "/api/me/password", {
        old_password: fd.get("old_password"),
        new_password: fd.get("new_password"),
      });
      state.modal = null;
      toast("تم تغيير كلمة المرور");
      render();
    } else if (form.id === "modal-reset-user-pw-form") {
      await api("PUT", `/api/users/${state.modal.userId}`, { password: fd.get("password") });
      state.modal = null;
      await loadCurrentRoute();
      toast("تم تعيين كلمة المرور");
      render();
    } else if (form.id === "restore-upload-form") {
      const file = fd.get("file");
      if (!file || !file.size) throw new Error("اختر ملف قاعدة بيانات");
      if (!window.confirm("استعادة هذا الملف ستستبدل قاعدة البيانات الحالية بعد أخذ نسخة أمان. متابعة؟")) return;
      const buf = await file.arrayBuffer();
      await api("POST", "/api/backups/restore", null, { rawBytes: buf });
      toast("تمت الاستعادة بنجاح");
      await initApp();
    }
  } catch (err) {
    const inlineTarget = form.id === "login-form"
      ? document.getElementById("login-err")
      : (form.id === "must-change-form"
        ? document.getElementById("must-change-err")
        : (form.id === "setup-form" ? document.getElementById("setup-err") : null));
    if (inlineTarget) {
      inlineTarget.innerHTML = `<div class="alert alert-red">${esc(err.message)}</div>`;
    }
    toast(err.message, "err");
  }
});

initApp();
