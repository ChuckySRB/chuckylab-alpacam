"""SQLite history, incremental log cursors, and alert state."""

import contextlib
import secrets
import sqlite3
import time
from collections.abc import Generator, Iterable
from pathlib import Path

SQLValue = str | int | float | bytes | None
Sample = tuple[str, str, int, float]
WebEvent = tuple[str, int, str | None, int, int | None, float | None]


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode = WAL;
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value BLOB);
                CREATE TABLE IF NOT EXISTS samples (
                    scope TEXT, metric TEXT, ts INTEGER, value REAL,
                    PRIMARY KEY (scope, metric, ts)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS sample_time ON samples(ts);
                CREATE TABLE IF NOT EXISTS rollups (
                    scope TEXT, metric TEXT, ts INTEGER, total REAL, n INTEGER,
                    PRIMARY KEY (scope, metric, ts)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS rollup_time ON rollups(ts);
                CREATE TABLE IF NOT EXISTS cursors (
                    source TEXT PRIMARY KEY, device INTEGER, inode INTEGER, offset INTEGER
                );
                CREATE TABLE IF NOT EXISTS web (
                    site TEXT, ts INTEGER, status INTEGER, n INTEGER,
                    bytes INTEGER, timings INTEGER, latency REAL,
                    PRIMARY KEY (site, ts, status)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS web_time ON web(ts);
                CREATE TABLE IF NOT EXISTS clients (
                    site TEXT, ts INTEGER, client TEXT, n INTEGER,
                    PRIMARY KEY (site, ts, client)
                ) WITHOUT ROWID;
                CREATE INDEX IF NOT EXISTS client_time ON clients(ts);
                CREATE TABLE IF NOT EXISTS ssh (
                    ts INTEGER, kind TEXT, n INTEGER, PRIMARY KEY (ts, kind)
                ) WITHOUT ROWID;
                CREATE TABLE IF NOT EXISTS observed_ports (
                    key TEXT PRIMARY KEY, first INTEGER, last INTEGER
                );
                CREATE TABLE IF NOT EXISTS alerts (
                    key TEXT PRIMARY KEY, level TEXT, message TEXT,
                    first INTEGER, last INTEGER, active INTEGER
                );
            """)
            db.execute(
                "INSERT OR IGNORE INTO settings VALUES ('salt', ?)", (secrets.token_bytes(32),)
            )
            self.salt: bytes = db.execute("SELECT value FROM settings WHERE key='salt'").fetchone()[
                0
            ]

    @contextlib.contextmanager
    def connect(self) -> Generator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def samples(self, rows: Iterable[Sample]) -> None:
        with self.connect() as db:
            db.executemany("INSERT OR REPLACE INTO samples VALUES (?, ?, ?, ?)", rows)

    def history(self, scope: str, seconds: int, step: int) -> list[dict[str, float | int | str]]:
        since = int(time.time()) - seconds
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """
                SELECT ts / ? * ? AS bucket, metric, sum(total) / sum(n) AS value
                FROM (
                    SELECT ts, metric, value AS total, 1 AS n FROM samples
                    WHERE scope = ? AND ts >= ?
                    UNION ALL
                    SELECT ts, metric, total, n FROM rollups
                    WHERE scope = ? AND ts >= ?
                )
                GROUP BY bucket, metric ORDER BY bucket
            """,
                    (step, step, scope, since, scope, since),
                )
            ]

    def prune(self, now: int, raw_hours: int, history_days: int, web_days: int) -> None:
        cutoff = (now - raw_hours * 3600) // 300 * 300
        history = now - history_days * 86400
        web = now - web_days * 86400
        with self.connect() as db:
            db.execute(
                """
                INSERT INTO rollups
                SELECT scope, metric, ts / 300 * 300 AS bucket, sum(value), count(*)
                FROM samples WHERE ts < ? GROUP BY scope, metric, bucket
                ON CONFLICT (scope, metric, ts) DO UPDATE SET
                    total = total + excluded.total, n = n + excluded.n
            """,
                (cutoff,),
            )
            db.execute("DELETE FROM samples WHERE ts < ?", (cutoff,))
            db.execute("DELETE FROM rollups WHERE ts < ?", (history,))
            db.execute("DELETE FROM web WHERE ts < ?", (web,))
            db.execute("DELETE FROM clients WHERE ts < ?", (web,))
            db.execute("DELETE FROM ssh WHERE ts < ?", (history,))
            db.execute("DELETE FROM alerts WHERE active=0 AND last < ?", (history,))
            db.execute("DELETE FROM observed_ports WHERE last < ?", (history,))

    def cursor(self, source: str) -> tuple[int, int, int] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT device, inode, offset FROM cursors WHERE source = ?", (source,)
            ).fetchone()
            return (row[0], row[1], row[2]) if row else None

    def ingest(
        self,
        source: str,
        cursor: tuple[int, int, int],
        web: Iterable[WebEvent] = (),
        ssh: Iterable[tuple[int, str]] = (),
    ) -> None:
        with self.connect() as db:
            for site, ts, client, status, size, latency in web:
                db.execute(
                    """
                    INSERT INTO web VALUES (?, ?, ?, 1, ?, ?, ?)
                    ON CONFLICT (site, ts, status) DO UPDATE SET n = n + 1,
                    bytes = CASE WHEN bytes IS NULL AND excluded.bytes IS NULL THEN NULL
                                 ELSE coalesce(bytes, 0) + coalesce(excluded.bytes, 0) END,
                    timings = timings + excluded.timings, latency = latency + excluded.latency
                """,
                    (site, ts, status, size, int(latency is not None), latency or 0),
                )
                if client is not None:
                    db.execute(
                        """
                        INSERT INTO clients VALUES (?, ?, ?, 1)
                        ON CONFLICT (site, ts, client) DO UPDATE SET n = n + 1
                    """,
                        (site, ts, client),
                    )
            db.executemany(
                """
                INSERT INTO ssh VALUES (?, ?, 1)
                ON CONFLICT (ts, kind) DO UPDATE SET n = n + 1
            """,
                ssh,
            )
            db.execute("INSERT OR REPLACE INTO cursors VALUES (?, ?, ?, ?)", (source, *cursor))

    def web_summary(self, site: str, since: int, step: int) -> dict[str, object]:
        with self.connect() as db:
            rows = db.execute(
                """
                SELECT sum(n), sum(bytes), sum(latency) / nullif(sum(timings), 0),
                       sum(CASE WHEN status = 2 THEN n ELSE 0 END),
                       sum(CASE WHEN status = 3 THEN n ELSE 0 END),
                       sum(CASE WHEN status = 4 THEN n ELSE 0 END),
                       sum(CASE WHEN status = 5 THEN n ELSE 0 END)
                FROM web WHERE site = ? AND ts >= ?
            """,
                (site, since),
            ).fetchone()
            unique = db.execute(
                "SELECT count(DISTINCT client) FROM clients WHERE site = ? AND ts >= ?",
                (site, since),
            ).fetchone()[0]
            history = db.execute(
                """
                SELECT ts / ? * ? AS ts, sum(n) AS requests FROM web
                WHERE site = ? AND ts >= ? GROUP BY 1 ORDER BY 1
            """,
                (step, step, site, since),
            )
            return {
                "requests": rows[0] or 0,
                "bytes": rows[1],
                "latency_ms": rows[2],
                "2xx": rows[3] or 0,
                "3xx": rows[4] or 0,
                "4xx": rows[5] or 0,
                "5xx": rows[6] or 0,
                "visitors": unique,
                "history": [dict(row) for row in history],
            }

    def ssh_summary(self, since: int) -> dict[str, int]:
        with self.connect() as db:
            return dict(
                tuple(row)
                for row in db.execute(
                    "SELECT kind, sum(n) FROM ssh WHERE ts >= ? GROUP BY kind", (since,)
                )
            )

    def http_bursts(self, since: int, threshold: int) -> list[tuple[str, int]]:
        with self.connect() as db:
            return [
                (row[0], row[1])
                for row in db.execute(
                    """
                SELECT site, max(requests) FROM (
                    SELECT site, sum(n) AS requests FROM clients WHERE ts >= ? GROUP BY site, client
                    HAVING sum(n) >= ?
                ) GROUP BY site
            """,
                    (since, threshold),
                )
            ]

    def port_times(self, keys: list[str], now: int) -> dict[str, int]:
        with self.connect() as db:
            known = db.execute("SELECT EXISTS (SELECT 1 FROM observed_ports)").fetchone()[0]
            db.executemany(
                """
                INSERT INTO observed_ports VALUES (?, ?, ?)
                ON CONFLICT (key) DO UPDATE SET last = excluded.last
            """,
                ((key, now if known else 0, now) for key in keys),
            )
            return {
                row[0]: row[1]
                for row in db.execute(
                    "SELECT key, first FROM observed_ports WHERE last = ?", (now,)
                )
            }

    def update_alerts(self, alerts: list[tuple[str, str, str]], now: int) -> None:
        with self.connect() as db:
            db.executemany(
                """
                INSERT INTO alerts VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT (key) DO UPDATE SET level=excluded.level, message=excluded.message,
                    first=CASE WHEN active=1 THEN first ELSE excluded.first END,
                    last=excluded.last, active=1
            """,
                ((*alert, now, now) for alert in alerts),
            )
            db.execute("UPDATE alerts SET active=0 WHERE active=1 AND last < ?", (now,))

    def alerts(self) -> list[dict[str, SQLValue]]:
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    "SELECT * FROM alerts ORDER BY active DESC, last DESC LIMIT 100"
                )
            ]
