"""SQLite application memory is distinct from thread checkpoint state."""

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from pydantic import Field

from finsight.models.digest import CompanyState, DigestEvent
from finsight.models.schemas import Company, Model, ResearchReport
from finsight.models.thesis import Evidence, JournalEntry, Thesis


class Preferences(Model):
    years: int = Field(default=5, ge=3, le=10)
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
                CREATE TABLE IF NOT EXISTS theses (ticker TEXT, demo INTEGER, body TEXT, PRIMARY KEY (ticker, demo));
                CREATE TABLE IF NOT EXISTS journal (id TEXT PRIMARY KEY, ticker TEXT, demo INTEGER, body TEXT);
                CREATE TABLE IF NOT EXISTS evidence (ticker TEXT, demo INTEGER, metric TEXT, body TEXT, PRIMARY KEY (ticker, demo, metric));
                CREATE TABLE IF NOT EXISTS check_states (ticker TEXT, demo INTEGER, body TEXT, PRIMARY KEY (ticker, demo));
                CREATE TABLE IF NOT EXISTS digest_events (id TEXT PRIMARY KEY, demo INTEGER, created TEXT, body TEXT);
                CREATE TABLE IF NOT EXISTS event_emails (event_id TEXT, kind TEXT, PRIMARY KEY (event_id, kind));
                CREATE TABLE IF NOT EXISTS alert_state (name TEXT PRIMARY KEY, value TEXT);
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

    def theses(self, demo: bool) -> list[Thesis]:
        """Demo and live notes never mix."""
        with self.connect() as db:
            rows = db.execute("SELECT body FROM theses WHERE demo=? ORDER BY ticker", (demo,))
            return [Thesis.model_validate_json(r[0]) for r in rows]

    def journal(self, ticker: str, demo: bool) -> list[JournalEntry]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT body FROM journal WHERE ticker=? AND demo=? ORDER BY rowid DESC",
                (ticker, demo),
            )
            return [JournalEntry.model_validate_json(r[0]) for r in rows]

    def evidence(self, ticker: str, demo: bool) -> dict[str, Evidence]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT metric,body FROM evidence WHERE ticker=? AND demo=?", (ticker, demo)
            )
            return {r[0]: Evidence.model_validate_json(r[1]) for r in rows}

    def record_evidence(self, ticker: str, demo: bool, evidence: dict[str, Evidence]):
        """Automatic, like run tracking: the latest figures that conditions are checked on."""
        rows = [(ticker, demo, name, item.model_dump_json()) for name, item in evidence.items()]
        with self.connect() as db:
            db.executemany("INSERT OR REPLACE INTO evidence VALUES (?,?,?,?)", rows)

    def check_state(self, ticker: str, demo: bool) -> CompanyState | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT body FROM check_states WHERE ticker=? AND demo=?", (ticker, demo)
            ).fetchone()
        return CompanyState.model_validate_json(row[0]) if row else None

    def save_check(self, state: CompanyState, events: list[DigestEvent]):
        """Store both together, so an interrupted check is repeated and never half-recorded."""
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO check_states VALUES (?,?,?)",
                (state.ticker, state.demo, state.model_dump_json()),
            )
            db.executemany(
                "INSERT OR IGNORE INTO digest_events VALUES (?,?,?,?)",
                [(e.id, e.demo, e.created_at.isoformat(), e.model_dump_json()) for e in events],
            )

    def digest_events(self, demo: bool, since: datetime) -> list[DigestEvent]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT body FROM digest_events WHERE demo=? AND created>=? ORDER BY created DESC",
                (demo, since.isoformat()),
            )
            return [DigestEvent.model_validate_json(r[0]) for r in rows]

    def unsent_events(self, kind: str) -> list[DigestEvent]:
        """Live events not yet sent in this kind of email, oldest first."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT body FROM digest_events WHERE demo=0 AND created>=? AND id NOT IN "
                "(SELECT event_id FROM event_emails WHERE kind=?) ORDER BY created",
                (self.alert_value("since") or "", kind),
            )
            return [DigestEvent.model_validate_json(r[0]) for r in rows]

    def mark_emailed(self, sent: dict[str, list[DigestEvent]], values: dict[str, str]):
        """Record sent events by kind together with any schedule values."""
        with self.connect() as db:
            db.executemany(
                "INSERT OR IGNORE INTO event_emails VALUES (?,?)",
                [(event.id, kind) for kind, events in sent.items() for event in events],
            )
            db.executemany("INSERT OR REPLACE INTO alert_state VALUES (?,?)", values.items())

    def alert_value(self, name: str) -> str | None:
        with self.connect() as db:
            row = db.execute("SELECT value FROM alert_state WHERE name=?", (name,)).fetchone()
        return row[0] if row else None

    def set_alert_values(self, values: dict[str, str]):
        self.mark_emailed({}, values)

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
        elif kind == "save_thesis":
            thesis = Thesis.model_validate(action["thesis"])
            db.execute(
                "INSERT OR REPLACE INTO theses VALUES (?,?,?)",
                (thesis.ticker, thesis.demo, thesis.model_dump_json()),
            )
        elif kind == "delete_thesis":
            db.execute(
                "DELETE FROM theses WHERE ticker=? AND demo=?", (action["ticker"], action["demo"])
            )
        elif kind == "add_journal_entry":
            entry = JournalEntry.model_validate(action["entry"])
            key = (entry.corrects, entry.ticker, entry.demo)
            if (
                entry.corrects
                and not db.execute(
                    "SELECT 1 FROM journal WHERE id=? AND ticker=? AND demo=?", key
                ).fetchone()
            ):
                raise ValueError("The entry being corrected was not found.")
            # Plain INSERT: an existing entry is never overwritten.
            db.execute(
                "INSERT INTO journal VALUES (?,?,?,?)",
                (entry.id, entry.ticker, entry.demo, entry.model_dump_json()),
            )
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
