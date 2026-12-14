"""SQLite application memory is distinct from thread checkpoint state."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from pydantic import Field

from finsight.models.schemas import Company, Model, ResearchReport


class Preferences(Model):
    years: int = Field(default=5, ge=3, le=5)
    horizon: str = "long_term"
    priority_metrics: list[str] = Field(
        default_factory=lambda: ["free_cash_flow", "debt", "revenue_growth"]
    )
    detail: str = "detailed"


class MemoryManager:
    def __init__(self, data_dir: Path):
        self.root = data_dir
        self.path = data_dir / "db" / "memory.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS watchlist (ticker TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS preferences (id INTEGER PRIMARY KEY, body TEXT);
                CREATE TABLE IF NOT EXISTS reports (id TEXT PRIMARY KEY, ticker TEXT, body TEXT, markdown TEXT);
                CREATE TABLE IF NOT EXISTS actions (id TEXT PRIMARY KEY, body TEXT);
                CREATE TABLE IF NOT EXISTS managed_exports (name TEXT PRIMARY KEY);
                CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, ticker TEXT, status TEXT, updated TEXT);
            """)

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=20)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def watchlist(self):
        with self.connect() as db:
            return [r[0] for r in db.execute("SELECT ticker FROM watchlist ORDER BY ticker")]

    def preferences(self) -> Preferences:
        with self.connect() as db:
            row = db.execute("SELECT body FROM preferences WHERE id=1").fetchone()
        return Preferences.model_validate_json(row[0]) if row else Preferences()

    def reports(self):
        with self.connect() as db:
            return [
                {"run_id": r[0], "ticker": r[1]}
                for r in db.execute("SELECT id,ticker FROM reports ORDER BY rowid DESC")
            ]

    def load_report(self, run_id: str):
        with self.connect() as db:
            row = db.execute("SELECT body FROM reports WHERE id=?", (run_id,)).fetchone()
        return ResearchReport.model_validate_json(row[0]) if row else None

    def track_run(self, run_id, ticker, status):
        from datetime import UTC, datetime

        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO runs VALUES (?,?,?,?)",
                (run_id, ticker, status, datetime.now(UTC).isoformat()),
            )

    def runs(self):
        with self.connect() as db:
            return [
                {"id": r[0], "ticker": r[1], "status": r[2]}
                for r in db.execute(
                    "SELECT id,ticker,status FROM runs ORDER BY updated DESC LIMIT 30"
                )
            ]

    def apply_approved(self, action_id: str, action: dict) -> str:
        """Called only by the post-interrupt workflow node; effects are replay-safe by action id."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT body FROM actions WHERE id=?", (action_id,)).fetchone()
            if previous:
                result = previous[0]
            else:
                result = self._apply_transaction(db, action_id, action)
        # Reconcile even when replaying an already committed action after a crash.
        self.materialize_reports()
        self.sync_store()
        return result

    def _apply_transaction(self, db, action_id, action):
        kind = action["kind"]
        if kind in ("add_watchlist", "remove_watchlist"):
            ticker = Company.valid_ticker(action["ticker"])
            if kind == "add_watchlist":
                db.execute("INSERT OR IGNORE INTO watchlist VALUES (?)", (ticker,))
            else:
                db.execute("DELETE FROM watchlist WHERE ticker=?", (ticker,))
        elif kind == "preferences":
            prefs = Preferences.model_validate(action["preferences"])
            db.execute(
                "INSERT OR REPLACE INTO preferences VALUES (1,?)", (prefs.model_dump_json(),)
            )
        elif kind == "save_report":
            report = ResearchReport.model_validate(action["report"])
            from finsight.reports.generator import render_report

            markdown = render_report(report)
            db.execute(
                "INSERT OR REPLACE INTO reports VALUES (?,?,?,?)",
                (report.run_id, report.company.ticker, report.model_dump_json(), markdown),
            )
        elif kind == "delete_report":
            db.execute("DELETE FROM reports WHERE id=?", (action["run_id"],))
        else:
            raise ValueError("Unknown persistence action.")
        result = f"Approved action completed: {kind}"
        db.execute("INSERT INTO actions VALUES (?,?)", (action_id, result))
        return result

    def materialize_reports(self):
        """SQLite is authoritative; exports can be regenerated after a interrupted disk write."""
        directory = self.root / "reports"
        directory.mkdir(exist_ok=True)
        with self.connect() as db:
            rows = db.execute("SELECT id,markdown FROM reports").fetchall()
            managed = {r[0] for r in db.execute("SELECT name FROM managed_exports")}
        expected = set()
        for run_id, markdown in rows:
            # Saved IDs are generated UUIDs, still validate at the file boundary.
            import uuid

            safe_id = uuid.UUID(run_id).hex
            path = directory / f"{safe_id}.md"
            expected.add(path.name)
            temp = path.with_suffix(".tmp")
            temp.write_text(markdown, encoding="utf-8")
            temp.replace(path)
        for name in managed - expected:
            # Delete only exports explicitly registered by this application.
            if Path(name).name == name:
                (directory / name).unlink(missing_ok=True)
        with self.connect() as db:
            db.execute("DELETE FROM managed_exports")
            db.executemany("INSERT INTO managed_exports VALUES (?)", [(n,) for n in expected])

    def sync_store(self):
        from deepagents.backends import StoreBackend
        from langgraph.store.sqlite import SqliteStore

        with SqliteStore.from_conn_string(str(self.root / "db" / "store.sqlite")) as store:
            store.setup()
            backend = StoreBackend(store=store, namespace=lambda _: ("finsight", "local"))
            content = json.dumps(
                {"preferences": self.preferences().model_dump(), "watchlist": self.watchlist()},
                indent=2,
            )
            # Delete then write to support both initial and updated memory projections.
            backend.delete("/profile.json")
            backend.write("/profile.json", content)
