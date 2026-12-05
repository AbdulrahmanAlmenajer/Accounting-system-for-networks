"""أخطاء واجهة البرمجة ودوال التحقق الصارمة من المدخلات."""
import datetime
import decimal
import re

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_INT_RE = re.compile(r"^[+-]?\d+$")


class ApiError(Exception):
    def __init__(self, status, message, code="error", details=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.details = details

    def to_dict(self):
        out = {"error": self.message, "code": self.code}
        if self.details is not None:
            out["details"] = self.details
        return out


def bad(message="طلب غير صالح", code="bad_request", details=None):
    return ApiError(400, message, code, details)


def unauthorized(message="يلزم تسجيل الدخول", code="unauthorized"):
    return ApiError(401, message, code)


def forbidden(message="ليست لديك صلاحية لهذا الإجراء", code="forbidden"):
    return ApiError(403, message, code)


def not_found(message="غير موجود", code="not_found", details=None):
    return ApiError(404, message, code, details)


def conflict(message="تعارض في البيانات", code="conflict", details=None):
    return ApiError(409, message, code, details)


def unprocessable(message="بيانات غير صالحة للمعالجة", code="unprocessable", details=None):
    return ApiError(422, message, code, details)


def as_date(val, label="التاريخ"):
    if not isinstance(val, str):
        raise bad(f"{label} غير صالح")
    s = val.strip()
    if not _DATE_RE.fullmatch(s):
        raise bad(f"{label} يجب أن يكون بصيغة YYYY-MM-DD")
    try:
        datetime.date.fromisoformat(s)
    except ValueError as exc:
        raise bad(f"{label} غير صالح") from exc
    return s


def as_int(val, label="القيمة", min_val=None, max_val=None, required=True):
    if val is None or (isinstance(val, str) and val.strip() == ""):
        if not required:
            return None
        raise bad(f"{label} مطلوب")
    if isinstance(val, bool):
        raise bad(f"{label} يجب أن يكون عدداً صحيحاً")
    if isinstance(val, int):
        n = val
    elif isinstance(val, str):
        s = val.strip()
        if not _INT_RE.fullmatch(s):
            raise bad(f"{label} يجب أن يكون عدداً صحيحاً")
        n = int(s)
    else:
        raise bad(f"{label} يجب أن يكون عدداً صحيحاً")
    if min_val is not None and n < min_val:
        raise bad(f"{label} يجب ألا يقل عن {min_val:,}")
    if max_val is not None and n > max_val:
        raise bad(f"{label} يجب ألا يتجاوز {max_val:,}")
    return n


def as_price_x100(val, label="السعر"):
    if val is None or (isinstance(val, str) and val.strip() == ""):
        raise bad(f"{label} مطلوب")
    if isinstance(val, bool):
        raise bad(f"{label} غير صالح")
    try:
        dec = decimal.Decimal(str(val).strip())
    except (decimal.InvalidOperation, ValueError) as exc:
        raise bad(f"{label} غير صالح") from exc
    if not dec.is_finite():
        raise bad(f"{label} غير صالح")
    if dec <= 0:
        raise bad(f"{label} يجب أن يكون أكبر من صفر")
    scaled = dec * 100
    if scaled != int(scaled):
        raise bad(f"{label}: بحد أقصى خانتان عشريتان")
    return int(scaled)


def as_text(val, label="النص", required=False, maxlen=500):
    if val is None:
        if required:
            raise bad(f"{label} مطلوب")
        return ""
    if not isinstance(val, str):
        raise bad(f"{label} يجب أن يكون نصاً")
    s = val.strip()
    if required and not s:
        raise bad(f"{label} مطلوب")
    if len(s) > maxlen:
        raise bad(f"{label} أطول من {maxlen} حرفاً")
    return s


def as_reason(val, label="السبب"):
    return as_text(val, label, required=True, maxlen=300)
