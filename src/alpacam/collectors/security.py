"""Informational local security signals."""

import time
from collections.abc import Mapping

from alpacam.collectors.logs import collect_ssh
from alpacam.collectors.ports import SocketRow
from alpacam.config import Config
from alpacam.store import Store


class SecurityCollector:
    def __init__(self, config: Config, store: Store):
        self.config = config
        self.store = store
        self.streaks: dict[str, int] = {}
        self.observed_active: dict[str, str] = {}

    def collect(
        self,
        metrics: Mapping[str, float | None],
        services: list[dict[str, object]],
        ports: list[SocketRow],
        facts: dict[str, object],
    ) -> dict[str, object]:
        ssh_source = collect_ssh(self.config, self.store)
        now = int(time.time())
        since = (now - 600) // 60 * 60
        ssh = self.store.ssh_summary(since)
        rules = self.config.rules
        alerts: list[tuple[str, str, str]] = []
        checks = [
            ("cpu", rules.cpu_percent, "Critical", "CPU utilization"),
            ("ram", rules.ram_percent, "Critical", "Memory utilization"),
            ("disk", rules.disk_percent, "Critical", "Storage utilization"),
            ("temperature", rules.temperature_c, "Critical", "CPU temperature"),
            ("rx", rules.network_spike_bytes_per_second, "Warning", "Download rate"),
            ("tx", rules.network_spike_bytes_per_second, "Warning", "Upload rate"),
        ]
        for metric, limit, level, label in checks:
            value = metrics.get(metric)
            exceeded = bool(limit and value is not None and value >= limit)
            self.streaks[metric] = self.streaks.get(metric, 0) + 1 if exceeded else 0
            if self.streaks[metric] >= rules.consecutive_samples:
                alerts.append((metric, level, f"{label} is above its configured threshold"))
        if rules.ssh_failed_10m and ssh.get("failed", 0) >= rules.ssh_failed_10m:
            alerts.append(("ssh", "Warning", f"{ssh['failed']} failed SSH events in ~10 minutes"))
        if rules.http_requests_per_client_10m:
            for site, count in self.store.http_bursts(since, rules.http_requests_per_client_10m):
                alerts.append(
                    (f"http:{site}", "Warning", f"{site}: {count} requests from one address")
                )
        observed = set()
        for service in services:
            key, status = str(service["id"]), service["status"]
            observed.add(key)
            active = status in ("running", "active", "reloading")
            if active and service["kind"] != "process" and service["processes"]:
                self.observed_active[key] = str(service["name"])
            if not active and (key in self.observed_active or service["expected"]):
                alerts.append((f"service:{key}", "Warning", f"{service['name']} is {status}"))
        for key, name in self.observed_active.items():
            if key not in observed:
                alerts.append((f"service:{key}", "Warning", f"{name} is no longer observed"))
        for port in ports:
            if port["new"]:
                alerts.append(
                    (
                        f"port:{port['key']}",
                        "Warning",
                        f"New listener on {port['address']}:{port['port']} ({port['protocol']})",
                    )
                )
        self.store.update_alerts(alerts, now)
        return {
            "ssh_source": ssh_source,
            "ssh_24h": self.store.ssh_summary((now - 86400) // 60 * 60),
            "firewall": facts.get("firewall"),
            "blocked_ips": facts.get("blocked_ips"),
            "proxy": self.config.proxy_routes,
            "alerts": self.store.alerts(),
        }
