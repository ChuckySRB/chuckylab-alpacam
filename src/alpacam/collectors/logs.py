"""Incrementally ingest access and SSH logs without storing raw requests or IPs."""

import hashlib
import ipaddress
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from alpacam.config import Config, Site
from alpacam.store import Store, WebEvent

COMBINED = re.compile(r'^(\S+) \S+ \S+ \[(.*?)\] "(?:[^"\\]|\\.)*" (\d{3}) (\d+|-)')
SYSLOG = re.compile(r"^(\w{3}\s+\d+ \d\d:\d\d:\d\d|\S+)\s+\S+\s+sshd(?:-session)?\[\d+\]: (.*)")
FAILED = re.compile(r"^Failed (?:password|publickey|keyboard-interactive\S*|none) for ")
ACCEPTED = re.compile(r"^Accepted \S+ for ")
BATCH_BYTES = 1024 * 1024
MAX_LINE = 64 * 1024


def parse_access(
    line: str, fmt: str
) -> tuple[int, str, int, int | None, float | None, str | None] | None:
    try:
        if fmt == "nginx_json":
            item = json.loads(line)
            timestamp = int(float(item["time"]))
            client = str(item["client"])
            status = int(item["status"])
            size = int(item["bytes"]) if item.get("bytes") not in (None, "-") else None
            latency = (
                float(item["duration"]) * 1000 if item.get("duration") not in (None, "-") else None
            )
            host = item.get("host")
        elif match := COMBINED.match(line):
            client, stamp, status_text, size_text = match.groups()
            timestamp = int(datetime.strptime(stamp, "%d/%b/%Y:%H:%M:%S %z").timestamp())
            status, size = int(status_text), int(size_text) if size_text != "-" else None
            latency = host = None
        else:
            return None
        if not 100 <= status <= 599 or (size is not None and size < 0):
            return None
        if latency is not None and not 0 <= latency < 86_400_000:
            latency = None
        return timestamp, client, status, size, latency, host
    except (ValueError, TypeError, KeyError, OverflowError):
        return None


def ssh_kind(message: str) -> str | None:
    if FAILED.match(message):
        return "failed"
    if ACCEPTED.match(message):
        return "accepted"
    return None


def parse_ssh(line: str, now: datetime) -> tuple[int, str] | None:
    match = SYSLOG.match(line)
    if not match or not (kind := ssh_kind(match[2])):
        return None
    stamp = match[1]
    try:
        if stamp[0].isdecimal():
            date = datetime.fromisoformat(stamp)
        else:
            date = datetime.strptime(f"{now.year} {stamp}", "%Y %b %d %H:%M:%S")
            if date.timestamp() > now.timestamp() + 86400:
                date = date.replace(year=now.year - 1)
        return int(date.timestamp()), kind
    except ValueError:
        return None


def read_batch(
    path: Path,
    cursor: tuple[int, int, int] | None,
) -> tuple[tuple[int, int, int], list[str]]:
    stat = path.stat()
    identity = (stat.st_dev, stat.st_ino)
    offset = 0
    if cursor and cursor[:2] == identity and cursor[2] <= stat.st_size:
        offset = cursor[2]
    elif cursor and cursor[:2] != identity:
        for rotated in sorted(path.parent.glob(path.name + ".*")):
            try:
                info = rotated.stat()
            except FileNotFoundError:
                continue
            if (info.st_dev, info.st_ino) == cursor[:2] and info.st_size > cursor[2]:
                return read_batch(rotated, cursor)
    lines = []
    with path.open("rb") as handle:
        opened = os.fstat(handle.fileno())
        if (opened.st_dev, opened.st_ino) != identity:
            return read_batch(path, cursor)
        handle.seek(offset)
        while handle.tell() - offset < BATCH_BYTES:
            start = handle.tell()
            data = handle.readline(MAX_LINE)
            if data.endswith(b"\n"):
                lines.append(data.decode("utf-8", errors="replace"))
                continue
            if len(data) == MAX_LINE:
                # Consume an oversized record without allocating its entire contents.
                while data and not data.endswith(b"\n"):
                    data = handle.readline(MAX_LINE)
                continue
            handle.seek(start)
            break
        return (*identity, handle.tell()), lines


class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalOnly())


def probe_site(site: Site) -> dict[str, object]:
    if not site.probe:
        return {"status": "Not configured", "code": None}
    headers = {"Host": site.probe_host} if site.probe_host else {}
    try:
        with OPENER.open(
            urllib.request.Request(site.probe, headers=headers), timeout=1.5
        ) as result:
            return {"status": "Reachable", "code": result.status}
    except urllib.error.HTTPError as exc:
        exc.close()
        return {"status": "Reachable" if exc.code < 400 else "HTTP error", "code": exc.code}
    except OSError:
        return {"status": "Unreachable", "code": None}


class WebCollector:
    def __init__(self, config: Config, store: Store):
        self.config, self.store = config, store
        self.probes: dict[str, dict[str, object]] = {}
        self.last_probe = float("-inf")
        self.log_status: dict[str, dict[str, object]] = {}

    def collect(self) -> dict[str, dict[str, object]]:
        paths: dict[Path, list[tuple[str, Site]]] = defaultdict(list)
        for key, site in self.config.sites.items():
            if site.log:
                paths[site.log].append((key, site))
        now = int(time.time())
        oldest = now - self.config.retention.web_days * 86400
        status: dict[str, dict[str, object]] = {}
        for path, sites in paths.items():
            source = f"web:{path}"
            try:
                cursor, lines = read_batch(path, self.store.cursor(source))
            except OSError:
                for key, _ in sites:
                    status[key] = {"log_status": "Unreadable"}
                continue
            event_rows: list[WebEvent] = []
            parsed = 0
            for line in lines:
                event = parse_access(line, sites[0][1].format)
                if not event:
                    continue
                parsed += 1
                stamp, client, code, size, latency, host = event
                if not oldest <= stamp <= now + 60:
                    continue
                for key, site in sites:
                    if site.log_host is not None and site.log_host != host:
                        continue
                    client_id = None
                    if site.count_visitors:
                        try:
                            address = ipaddress.ip_address(client).packed
                            client_id = hashlib.blake2b(
                                address,
                                key=self.store.salt,
                                digest_size=16,
                            ).hexdigest()
                        except ValueError:
                            pass
                    event_rows.append(
                        (key, stamp // 60 * 60, client_id, code // 100, size, latency)
                    )
            self.store.ingest(source, cursor, event_rows)
            for key, _ in sites:
                previous = self.log_status.get(key, {})
                status[key] = {
                    "log_status": ("Unrecognized lines" if lines and not parsed else "Reading")
                    if lines
                    else previous.get("log_status", "Reading"),
                }
        self.log_status = status
        if time.monotonic() - self.last_probe >= 60:
            self.probes = {key: probe_site(site) for key, site in self.config.sites.items()}
            self.last_probe = time.monotonic()
        return {
            key: {
                "name": site.name,
                "domain": site.domain,
                "visitors_enabled": site.count_visitors,
                "log_status": "Not configured",
                **status.get(key, {}),
                **self.probes.get(key, {}),
            }
            for key, site in self.config.sites.items()
        }


def collect_ssh(config: Config, store: Store) -> str:
    now = time.time()
    oldest = int(now) - config.retention.history_days * 86400
    if config.auth_log:
        source = f"auth:{config.auth_log}"
        try:
            cursor, lines = read_batch(config.auth_log, store.cursor(source))
        except OSError:
            return "Unavailable"
        events = []
        for line in lines:
            if (event := parse_ssh(line, datetime.fromtimestamp(now))) and event[0] >= oldest:
                events.append((event[0] // 60 * 60, event[1]))
        store.ingest(source, cursor, ssh=events)
        return "Auth log"
    return collect_journal(store, now)


def collect_journal(store: Store, now: float) -> str:
    source = "journal:ssh"
    cursor = store.cursor(source)
    since = cursor[2] if cursor else int(now - 3600) * 1_000_000
    try:
        result = subprocess.run(
            [
                "journalctl",
                "-q",
                "--no-pager",
                "-o",
                "json",
                "--unit=ssh.service",
                "--unit=sshd.service",
                f"--since=@{since // 1_000_000}",
            ],
            capture_output=True,
            text=True,
            timeout=4,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return "Unavailable"
    events = []
    last = since
    for line in result.stdout.splitlines():
        try:
            item = json.loads(line)
            stamp = int(item["__REALTIME_TIMESTAMP"])
            if stamp <= since:
                continue
            last = max(last, stamp)
            if (kind := ssh_kind(str(item.get("MESSAGE", "")))) is not None:
                events.append((stamp // 60_000_000 * 60, kind))
        except (ValueError, KeyError, TypeError):
            continue
    store.ingest(source, (0, 0, last), ssh=events)
    return "Journald"
