-- نموذج بيانات نظام حسابات شبكة سبأ (القسم 6 من الخطة)
-- المبالغ بالريال أعداد صحيحة. الأسعار بالمئات (price_x100) لتفادي الفاصلة العائمة.

CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('admin','viewer')),
  pw_salt TEXT NOT NULL,
  pw_hash TEXT NOT NULL,
  must_change INTEGER NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id),
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS denominations (
  id INTEGER PRIMARY KEY,
  value_yer INTEGER NOT NULL UNIQUE CHECK (value_yer > 0),
  label TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1,
  sort INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS months (
  id INTEGER PRIMARY KEY,
  year INTEGER NOT NULL,
  month INTEGER NOT NULL CHECK (month BETWEEN 1 AND 12),
  status TEXT NOT NULL CHECK (status IN ('open','closed')),
  cutoff_date TEXT NOT NULL,
  closed_at TEXT,
  closed_by INTEGER REFERENCES users(id),
  close_note TEXT,
  auto_closed INTEGER NOT NULL DEFAULT 0,
  UNIQUE (year, month)
);

CREATE TABLE IF NOT EXISTS month_prices (
  month_id INTEGER NOT NULL REFERENCES months(id),
  denomination_id INTEGER NOT NULL REFERENCES denominations(id),
  price_x100 INTEGER NOT NULL CHECK (price_x100 > 0),
  suggested INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (month_id, denomination_id)
);

CREATE TABLE IF NOT EXISTS month_finance (
  month_id INTEGER PRIMARY KEY REFERENCES months(id),
  mgmt_salary INTEGER NOT NULL DEFAULT 0 CHECK (mgmt_salary >= 0),
  other_revenue INTEGER NOT NULL DEFAULT 0 CHECK (other_revenue >= 0),
  note TEXT
);

-- جرد افتتاحي عندي (مرة واحدة، يُعدَّل فقط ما دام الشهر الأول مفتوحاً)
CREATE TABLE IF NOT EXISTS opening_balances (
  denomination_id INTEGER PRIMARY KEY REFERENCES denominations(id),
  hand_qty INTEGER NOT NULL CHECK (hand_qty >= 0),
  as_of TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS print_batches (
  id INTEGER PRIMARY KEY,
  month_id INTEGER NOT NULL REFERENCES months(id),
  batch_date TEXT NOT NULL,
  denomination_id INTEGER NOT NULL REFERENCES denominations(id),
  qty INTEGER NOT NULL CHECK (qty > 0),
  label TEXT,
  voided INTEGER NOT NULL DEFAULT 0,
  void_reason TEXT,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS card_adjustments (
  id INTEGER PRIMARY KEY,
  month_id INTEGER NOT NULL REFERENCES months(id),
  adj_date TEXT NOT NULL,
  denomination_id INTEGER NOT NULL REFERENCES denominations(id),
  qty INTEGER NOT NULL CHECK (qty > 0),
  reason TEXT NOT NULL CHECK (reason IN ('test','gift','damaged','lost','other')),
  note TEXT,
  voided INTEGER NOT NULL DEFAULT 0,
  void_reason TEXT,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS month_counts (
  month_id INTEGER NOT NULL REFERENCES months(id),
  denomination_id INTEGER NOT NULL REFERENCES denominations(id),
  hand_counted INTEGER NOT NULL CHECK (hand_counted >= 0),
  PRIMARY KEY (month_id, denomination_id)
);

CREATE TABLE IF NOT EXISTS retailers (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  phone TEXT,
  active INTEGER NOT NULL DEFAULT 1,
  is_direct INTEGER NOT NULL DEFAULT 0,
  note TEXT
);

CREATE TABLE IF NOT EXISTS retailer_quota (
  retailer_id INTEGER NOT NULL REFERENCES retailers(id),
  denomination_id INTEGER NOT NULL REFERENCES denominations(id),
  qty INTEGER NOT NULL CHECK (qty >= 0),
  PRIMARY KEY (retailer_id, denomination_id)
);

-- opening: كمية افتتاحية (مع الفئة) أو دين افتتاحي (بلا فئة، amount_due)
-- settle : qty المباع، price_x100 مجمَّد وقت المحاسبة، amount_due = تقريب(qty*price)
-- payment: amount_paid فقط
CREATE TABLE IF NOT EXISTS retailer_moves (
  id INTEGER PRIMARY KEY,
  retailer_id INTEGER NOT NULL REFERENCES retailers(id),
  month_id INTEGER NOT NULL REFERENCES months(id),
  move_date TEXT NOT NULL,
  type TEXT NOT NULL CHECK (type IN ('opening','deliver','settle','return','payment')),
  denomination_id INTEGER REFERENCES denominations(id),
  qty INTEGER NOT NULL DEFAULT 0 CHECK (qty >= 0),
  price_x100 INTEGER,
  amount_due INTEGER NOT NULL DEFAULT 0 CHECK (amount_due >= 0),
  amount_paid INTEGER NOT NULL DEFAULT 0 CHECK (amount_paid >= 0),
  group_id INTEGER,
  note TEXT,
  voided INTEGER NOT NULL DEFAULT 0,
  void_reason TEXT,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_moves_retailer ON retailer_moves(retailer_id, voided);
CREATE INDEX IF NOT EXISTS ix_moves_month ON retailer_moves(month_id, voided);

CREATE TABLE IF NOT EXISTS expense_categories (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  active INTEGER NOT NULL DEFAULT 1
);

-- due_year/due_month بدل due_month_id: يصحّ معهما تسجيل دفعة مقدّمة لشهر لم يُفتح بعد
CREATE TABLE IF NOT EXISTS expenses (
  id INTEGER PRIMARY KEY,
  paid_date TEXT NOT NULL,
  due_year INTEGER NOT NULL,
  due_month INTEGER NOT NULL CHECK (due_month BETWEEN 1 AND 12),
  category_id INTEGER NOT NULL REFERENCES expense_categories(id),
  description TEXT NOT NULL,
  amount INTEGER NOT NULL CHECK (amount > 0),
  payee TEXT,
  note TEXT,
  voided INTEGER NOT NULL DEFAULT 0,
  void_reason TEXT,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_expenses_due ON expenses(due_year, due_month, voided);

CREATE TABLE IF NOT EXISTS partners (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  share_pct NUMERIC NOT NULL DEFAULT 0,
  active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS partner_entries (
  id INTEGER PRIMARY KEY,
  partner_id INTEGER NOT NULL REFERENCES partners(id),
  month_id INTEGER REFERENCES months(id),
  entry_date TEXT NOT NULL,
  type TEXT NOT NULL CHECK (type IN ('cash_in','work_in','withdrawal','distribution')),
  amount INTEGER NOT NULL CHECK (amount > 0),
  note TEXT,
  voided INTEGER NOT NULL DEFAULT 0,
  void_reason TEXT,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS debts (
  id INTEGER PRIMARY KEY,
  creditor TEXT NOT NULL,
  original_amount INTEGER NOT NULL CHECK (original_amount > 0),
  opened_date TEXT NOT NULL,
  note TEXT,
  status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','settled','written_off'))
);

CREATE TABLE IF NOT EXISTS debt_payments (
  id INTEGER PRIMARY KEY,
  debt_id INTEGER NOT NULL REFERENCES debts(id),
  pay_date TEXT NOT NULL,
  amount INTEGER NOT NULL CHECK (amount > 0),
  month_id INTEGER NOT NULL REFERENCES months(id),
  note TEXT,
  voided INTEGER NOT NULL DEFAULT 0,
  void_reason TEXT,
  created_by INTEGER REFERENCES users(id),
  created_at TEXT NOT NULL
);

-- لقطة الإقفال: أرقام مجمَّدة لا تتغير بعد الإقفال
CREATE TABLE IF NOT EXISTS month_close_lines (
  month_id INTEGER NOT NULL REFERENCES months(id),
  denomination_id INTEGER NOT NULL REFERENCES denominations(id),
  open_hand INTEGER NOT NULL,
  open_ret INTEGER NOT NULL,
  printed INTEGER NOT NULL,
  adj INTEGER NOT NULL,
  hand_close INTEGER NOT NULL,
  ret_close INTEGER NOT NULL,
  sold INTEGER NOT NULL,
  settled INTEGER NOT NULL,
  variance INTEGER NOT NULL,
  price_x100 INTEGER,
  amount INTEGER NOT NULL,
  PRIMARY KEY (month_id, denomination_id)
);

CREATE TABLE IF NOT EXISTS month_close_summary (
  month_id INTEGER PRIMARY KEY REFERENCES months(id),
  revenue INTEGER NOT NULL,
  other_revenue INTEGER NOT NULL,
  expenses_total INTEGER NOT NULL,
  mgmt_salary INTEGER NOT NULL,
  debt_payment INTEGER NOT NULL,
  carry_in INTEGER NOT NULL,
  distributable INTEGER NOT NULL,
  share_each INTEGER NOT NULL,
  carry_out INTEGER NOT NULL,
  partners_n INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  user_id INTEGER,
  username TEXT,
  entity TEXT NOT NULL,
  entity_id TEXT,
  action TEXT NOT NULL,
  before TEXT,
  after TEXT,
  reason TEXT
);
CREATE INDEX IF NOT EXISTS ix_audit_ts ON audit_log(id DESC);
