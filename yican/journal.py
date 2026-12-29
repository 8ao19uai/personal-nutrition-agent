"""只保存用户确认的结构化结果，不保存照片、密钥和完整对话。"""
import sqlite3
from contextlib import closing, contextmanager
from datetime import date
from pathlib import Path

from yican.meals.models import Meal, Nutrition

DEFAULT_DB = Path(__file__).resolve().parents[1] / ".local" / "journal.sqlite3"


class Journal:
    def __init__(self, path=DEFAULT_DB):
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._create_tables()

    def _create_tables(self):
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS meals (
                    id TEXT PRIMARY KEY, day TEXT NOT NULL, slot TEXT NOT NULL,
                    data TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1
                );
                CREATE INDEX IF NOT EXISTS meals_day ON meals(day);
                CREATE TABLE IF NOT EXISTS targets (day TEXT PRIMARY KEY, data TEXT NOT NULL);
            """)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            yield db

    def save(self, draft_id, day, slot, meal: Meal):
        with self.connect() as db:
            return self.insert(db, draft_id, day, slot, meal)

    @staticmethod
    def insert(db, draft_id, day, slot, meal):
        result = db.execute(
            "INSERT INTO meals(id,day,slot,data) VALUES(?,?,?,?) ON CONFLICT(id) DO NOTHING",
            (draft_id, day.isoformat(), slot, meal.model_dump_json()))
        return result.rowcount == 1

    def entries(self, day):
        with self.connect() as db:
            rows = db.execute("SELECT id,slot,data,version FROM meals WHERE day=? ORDER BY rowid DESC",
                              (day.isoformat(),))
            return [(i, slot, Meal.model_validate_json(data), v) for i, slot, data, v in rows]

    def update(self, key, version, day, slot, meal):
        with self.connect() as db:
            result = db.execute(
                "UPDATE meals SET day=?,slot=?,data=?,version=version+1 WHERE id=? AND version=?",
                (day.isoformat(), slot, meal.model_dump_json(), key, version))
            return result.rowcount == 1

    def delete(self, key, version):
        with self.connect() as db:
            return db.execute("DELETE FROM meals WHERE id=? AND version=?", (key, version)).rowcount == 1

    def set_targets(self, day, values: Nutrition):
        with self.connect() as db:
            db.execute("INSERT INTO targets VALUES(?,?) ON CONFLICT(day) DO UPDATE SET data=excluded.data",
                       (day.isoformat(), values.model_dump_json()))

    def adjacent_days(self, day):
        """只查最近两个有记录的日期，跳过空白日。"""
        with self.connect() as db:
            row = db.execute("""
                SELECT (SELECT MAX(day) FROM meals WHERE day < ?),
                       (SELECT MIN(day) FROM meals WHERE day > ?)
            """, (day.isoformat(), day.isoformat())).fetchone()
        return tuple(date.fromisoformat(d) if d else None for d in row)

    def target_period(self, day):
        """查出所选日的目标、起始日和下一次变更日。后者不属于本期。"""
        with self.connect() as db:
            effective = db.execute("SELECT day,data FROM targets WHERE day<=? ORDER BY day DESC LIMIT 1",
                                   (day.isoformat(),)).fetchone()
            later = db.execute("SELECT MIN(day) FROM targets WHERE day>?", (day.isoformat(),)).fetchone()[0]
        start = date.fromisoformat(effective[0]) if effective else None
        values = Nutrition.model_validate_json(effective[1]) if effective else None
        return values, start, date.fromisoformat(later) if later else None

    def targets(self, day):
        return self.target_period(day)[0]
