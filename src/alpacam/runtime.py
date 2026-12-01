"""Independent collector schedules and their latest snapshots."""

import asyncio
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from alpacam.collectors.logs import WebCollector
from alpacam.collectors.network import NetworkCollector
from alpacam.collectors.ports import SocketRow, collect_ports, socket_row
from alpacam.collectors.security import SecurityCollector
from alpacam.collectors.services import ContainerRates, ServicesCollector
from alpacam.collectors.system import SystemCollector
from alpacam.config import Config
from alpacam.store import Store

LOGGER = logging.getLogger(__name__)
ACTIVE = {"active", "running", "reloading"}


def read_facts(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    try:
        with path.open() as handle:
            result = json.load(handle)
        if not isinstance(result, dict) or not isinstance(result.get("updated_at"), (int, float)):
            return {}
        if not -60 <= time.time() - result["updated_at"] <= 180:
            return {}
        return result
    except (OSError, ValueError):
        return {}


class Runtime:
    def __init__(self, config: Config):
        self.config = config
        self.store = Store(config.server.database)
        self.system = SystemCollector(config)
        self.network = NetworkCollector(config)
        self.services = ServicesCollector(config)
        self.container_rates = ContainerRates()
        self.web = WebCollector(config, self.store)
        self.security = SecurityCollector(config, self.store)
        self.state: dict[str, Any] = {}
        self.health: dict[str, dict[str, object]] = {}
        self.owners: dict[int, str] = {}

    def sample(self, scope: str, metrics: dict[str, float | None]) -> None:
        now = int(time.time())
        self.store.samples(
            (scope, key, now, val) for key, val in metrics.items() if val is not None
        )

    def host(self) -> None:
        data, metrics = self.system.collect()
        self.sample("host", metrics)
        self.state["system"] = data

    def interfaces(self) -> None:
        data, metrics = self.network.collect()
        self.sample("network", metrics)
        self.state["network"] = data

    def inventory(self) -> None:
        facts = read_facts(self.config.facts_file)
        containers = self.container_rates.update(
            facts.get("containers") or [], facts.get("updated_at", 0)
        )
        rows, owners = self.services.collect(containers)
        now = int(time.time())
        self.store.samples(
            (str(row["id"]), metric, now, value)
            for row in rows
            for metric in ("cpu", "memory", "rx", "tx")
            if isinstance(value := row.get(metric), (int, float))
        )
        self.owners = owners
        self.state["services"] = rows

    def sockets(self) -> None:
        rows = collect_ports(self.owners)
        facts = read_facts(self.config.facts_file)
        existing = {row["key"]: row for row in rows if row["listening"]}
        for key, owner in (facts.get("listeners") or {}).items():
            if (row := existing.get(key)) and row["pid"] is None:
                pid = owner["pid"]
                row.update(pid=pid, process=owner["process"], service=self.owners.get(pid))
        for publication in facts.get("publications") or []:
            row = socket_row(
                publication["protocol"],
                "PUBLISHED",
                publication["address"],
                publication["port"],
                None,
                True,
                "Docker publication",
                "docker:" + publication["id"],
            )
            if current := existing.get(row["key"]):
                current.update(service=row["service"], source=row["source"])
            else:
                rows.append(row)
                existing[row["key"]] = row
        confirmations = self.config.reachability
        now = int(time.time())
        first = self.store.port_times(list(existing), now)
        for row in rows:
            seen = first.get(row["key"]) if row["listening"] else None
            row["first_seen"] = seen or None
            row["new"] = bool(seen and now - seen < 3600)
            if row["listening"] and confirmations.get(row["key"]) in {
                "Confirmed LAN",
                "Confirmed public",
            }:
                row["reachability"] = confirmations[row["key"]]
        self.state["ports"] = rows

    def websites(self) -> None:
        self.state["web"] = self.web.collect()

    def watch(self) -> None:
        host = self.state.get("system", {})
        network = self.state.get("network", {})
        disks = host.get("disks", [])
        measured_disks = [disk["percent"] for disk in disks if disk["percent"] is not None]
        metrics = {
            "cpu": host.get("cpu"),
            "ram": host.get("ram", {}).get("percent"),
            "disk": max(measured_disks, default=None),
            "temperature": host.get("temperature"),
            "rx": network.get("rx"),
            "tx": network.get("tx"),
        }
        self.state["security"] = self.security.collect(
            metrics,
            self.state.get("services", []),
            self.state.get("ports", []),
            read_facts(self.config.facts_file),
        )

    def maintenance(self) -> None:
        keep = self.config.retention
        self.store.prune(int(time.time()), keep.raw_hours, keep.history_days, keep.web_days)

    def collection(self, key: str, collector: Callable[[], None]) -> None:
        try:
            collector()
            self.health[key] = {"ok": True, "at": int(time.time())}
        except Exception:
            LOGGER.exception("Collector failed: %s", key)
            self.health[key] = {"ok": False, "at": int(time.time())}

    async def repeat(self, key: str, collector: Callable[[], None], every: int) -> None:
        while True:
            begin = time.monotonic()
            await asyncio.to_thread(self.collection, key, collector)
            await asyncio.sleep(max(0.1, every - (time.monotonic() - begin)))

    def tasks(self) -> list[asyncio.Task[None]]:
        interval = self.config.intervals
        schedule = [
            ("system", self.host, interval.system),
            ("network", self.interfaces, interval.network),
            ("services", self.inventory, interval.services),
            ("ports", self.sockets, interval.ports),
            ("web", self.websites, interval.web),
            ("security", self.watch, interval.security),
            ("maintenance", self.maintenance, 600),
        ]
        return [asyncio.create_task(self.repeat(key, fn, seconds)) for key, fn, seconds in schedule]

    def snapshot(self, summary: bool = False) -> dict[str, Any]:
        state = self.state.copy()
        ports: list[SocketRow] = state.get("ports", [])
        services = state.get("services", [])
        listening = [port for port in ports if port["listening"]]
        counts = {
            "services": sum(item["status"] in ACTIVE for item in services)
            if "services" in state
            else None,
            "listeners": len({port["key"] for port in listening}) if "ports" in state else None,
            "alerts": sum(
                bool(item["active"]) for item in state.get("security", {}).get("alerts", [])
            )
            if "security" in state
            else None,
        }
        by_service: dict[str, list[SocketRow]] = {}
        for row in listening:
            if owner := row["service"]:
                by_service.setdefault(owner, []).append(row)
        state["services"] = [
            {**service, "ports": by_service.get(service["id"], [])} for service in services
        ]
        state["health"] = self.health.copy()
        state["counts"] = counts
        state["now"] = int(time.time())
        if summary:
            state["ports"] = listening[:8]
            state["services"] = sorted(
                state["services"],
                key=lambda item: (item["status"] in ACTIVE, item["cpu"] or 0),
                reverse=True,
            )[:6]
        return state

    def sites(self, seconds: int, step: int) -> list[dict[str, Any]]:
        data = self.state.get("web", {})
        since = (int(time.time()) - seconds) // 60 * 60
        result = []
        for key, site in self.config.sites.items():
            current = data.get(key, {"name": site.name, "domain": site.domain})
            summary = self.store.web_summary(key, since, step) if site.log else {}
            if not site.count_visitors:
                summary["visitors"] = None
            if current.get("log_status") != "Reading" and not summary.get("requests"):
                summary = {}
            result.append({"id": key, **current, **summary})
        return result
