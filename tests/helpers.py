"""أدوات مساعدة لاختبارات المعادلات وحالات القبول والخادم."""
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from saba import db  # noqa: E402
from saba import engine as E  # noqa: E402, F401
from saba import reports as R  # noqa: E402, F401
from saba import services as S  # noqa: E402, F401

ADMIN = {"id": 1, "username": "admin", "name": "المدير", "role": "admin"}
VIEWER = {"id": 2, "username": "partner", "name": "شريك", "role": "viewer"}


class DbCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = pathlib.Path(self._tmp.name) / "test.db"
        self.backup_dir = pathlib.Path(self._tmp.name) / "backups"
        self.conn = db.connect(self.db_path)
        db.init_db(self.conn, admin_password="AdminPass123!")

    def tearDown(self):
        if getattr(self, "conn", None) is not None:
            try:
                self.conn.close()
            except Exception:
                pass
            self.conn = None
        if getattr(self, "_tmp", None) is not None:
            self._tmp.cleanup()
            self._tmp = None

    def d(self, value_yer):
        row = self.conn.execute("SELECT id FROM denominations WHERE value_yer=?", (value_yer,)).fetchone()
        if not row:
            raise AssertionError(f"فئة غير موجودة: {value_yer}")
        return row["id"]
