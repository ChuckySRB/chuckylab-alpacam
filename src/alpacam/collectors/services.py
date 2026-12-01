"""Discover services with Linux cgroups, systemd, and process ancestry."""

import hashlib
import re
import subprocess
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import psutil

from alpacam.collectors.network import counter_rate
from alpacam.config import Config, ServiceOverride

DOCKER = re.compile(r"(?:^|/)(?:docker-|docker/)([0-9a-f]{64})(?:\.scope)?(?:/|$)")
SUPERVISORS = {"systemd", "init", "bash", "sh", "dash", "zsh", "fish", "sshd", "tmux", "sudo"}
GENERIC_BINARIES = {
    "bash",
    "busybox",
    "deno",
    "dotnet",
    "java",
    "node",
    "perl",
    "php",
    "ruby",
    "sh",
}


@dataclass
class Process:
    pid: int
    ppid: int
    name: str
    started: float | None
    cpu: float | None
    rss: int | None
    cgroup: str | None
    binary: str | None = None
    uid: int | None = None


def classify_cgroup(path: str | None) -> tuple[str, str] | None:
    if not path:
        return None
    if match := DOCKER.search(path):
        return "docker:" + match[1], path[: match.end()].rstrip("/")
    current = Path(path)
    for node in (current, *current.parents):
        if node.name.endswith(".service") and not node.name.startswith("user@"):
            if path.startswith("/user.slice/"):
                owner = next((part for part in current.parts if part.startswith("user-")), "")
                return f"systemd:{owner}:{node.name}", str(node)
            return f"systemd:{node.name}", str(node)
    return None


def process_identity(process: Process, processes: dict[int, Process]) -> tuple[str, str | None]:
    root = process
    if assigned := classify_cgroup(root.cgroup):
        return assigned
    while (
        (parent := processes.get(root.ppid))
        and 1 < parent.pid < 2**31
        and parent.name not in SUPERVISORS
        and parent.pid != root.pid
        and (root.started is None or parent.started is None or parent.started <= root.started)
    ):
        root = parent
        if assigned := classify_cgroup(root.cgroup):
            return assigned
    binary_name = Path(root.binary).name if root.binary else ""
    if (
        root.binary
        and root.uid is not None
        and binary_name not in GENERIC_BINARIES
        and not binary_name.startswith(("python", "luajit"))
    ):
        binary_id = hashlib.blake2s(root.binary.encode(), digest_size=5).hexdigest()
        return f"process:{binary_name}:{root.uid}:{binary_id}", None
    return f"process:{root.name}:{root.pid}", None


def cgroup_of(pid: int) -> str | None:
    try:
        text = Path(f"/proc/{pid}/cgroup").read_text()
        return next((line[3:] for line in text.splitlines() if line.startswith("0::")), None)
    except OSError:
        return None


def units() -> dict[str, str]:
    result = subprocess.run(
        [
            "systemctl",
            "list-units",
            "--type=service",
            "--all",
            "--plain",
            "--no-legend",
            "--no-pager",
        ],
        capture_output=True,
        text=True,
        timeout=3,
        check=True,
    )
    found = {}
    for line in result.stdout.splitlines():
        fields = line.split(maxsplit=4)
        if len(fields) >= 4 and fields[0].endswith(".service") and fields[2] != "inactive":
            found["systemd:" + fields[0]] = fields[2]
    return found


class ServicesCollector:
    def __init__(self, config: Config):
        self.overrides = config.services
        self.previous: dict[tuple[int, float | None], float] = {}
        self.cgroup_cpu: dict[str, float] = {}
        self.last = 0.0

    def inventory(self) -> dict[int, Process]:
        processes = {}
        for process in psutil.process_iter(
            [
                "pid",
                "ppid",
                "name",
                "create_time",
                "cpu_times",
                "memory_info",
                "status",
                "exe",
                "uids",
            ]
        ):
            info = process.info
            if info["status"] == psutil.STATUS_ZOMBIE or not info["name"]:
                continue
            pid = info["pid"]
            group = cgroup_of(pid)
            if pid != 1 and group == "/":
                continue
            mem, cpu = info["memory_info"], info["cpu_times"]
            processes[pid] = Process(
                pid,
                info["ppid"] or 0,
                info["name"],
                info["create_time"],
                cpu.user + cpu.system if cpu else None,
                mem.rss if mem else None,
                group,
                info["exe"],
                info["uids"].real if info["uids"] else None,
            )
        return processes

    def collect(
        self,
        containers: dict[str, dict[str, object]],
    ) -> tuple[list[dict[str, object]], dict[int, str]]:
        started = time.monotonic()
        elapsed = started - self.last
        now = time.time()
        processes = self.inventory()
        try:
            statuses = units()
        except (OSError, subprocess.SubprocessError):
            statuses = {}
        groups: dict[str, list[Process]] = defaultdict(list)
        paths: dict[str, str] = {}
        owners = {}
        for process in processes.values():
            key, path = process_identity(process, processes)
            if path:
                paths[key] = path
            groups[key].append(process)
            owners[process.pid] = key

        rows = []
        current_cpu = {}
        for key in sorted(set(statuses) | set(groups) | set(self.overrides) | set(containers)):
            members = groups[key]
            kind = key.split(":", 1)[0]
            container = containers.get(key, {})
            override = self.overrides.get(key, ServiceOverride())
            name = override.name or container.get("name") or key.split(":")[-1]
            if kind == "process" and override.name is None and members:
                name = key.split(":", 2)[1]
            if kind == "docker" and not container and not override.name:
                name = str(name)[:12]
            measured_cpu = None
            memory = None
            if key in paths:
                base = Path("/sys/fs/cgroup") / paths[key].lstrip("/")
                try:
                    stats = dict(
                        line.split() for line in (base / "cpu.stat").read_text().splitlines()
                    )
                    counter = float(stats["usage_usec"]) / 1_000_000
                    current_cpu[key] = counter
                    if key in self.cgroup_cpu and counter >= self.cgroup_cpu[key]:
                        measured_cpu = (counter - self.cgroup_cpu[key]) / elapsed * 100
                except (OSError, ValueError, KeyError):
                    pass
                try:
                    memory = int((base / "memory.current").read_text())
                except (OSError, ValueError):
                    pass
            if measured_cpu is None and members:
                rates = []
                for item in members:
                    previous = self.previous.get((item.pid, item.started))
                    if item.cpu is not None and previous is not None and item.cpu >= previous:
                        rates.append((item.cpu - previous) / elapsed * 100)
                if len(rates) == len(members):
                    measured_cpu = sum(rates)
            if memory is None and members and all(item.rss is not None for item in members):
                memory = sum(item.rss or 0 for item in members)
            since = min(
                (item.started for item in members if item.started is not None), default=None
            )
            if container.get("status") == "running":
                stamp = container.get("started_at")
                if isinstance(stamp, str):
                    try:
                        since = datetime.fromisoformat(stamp).timestamp()
                    except (ValueError, OverflowError):
                        pass
            status = (
                statuses.get(key)
                or container.get("status")
                or ("active" if members else "not observed")
            )
            rows.append(
                {
                    "id": key,
                    "name": name,
                    "kind": kind,
                    "status": status,
                    "group": override.group,
                    "urls": override.urls,
                    "expected": override.expected,
                    "cpu": round(measured_cpu, 2) if measured_cpu is not None else None,
                    "memory": memory,
                    "uptime": max(0, int(now - since)) if since is not None else None,
                    "rx": container.get("rx"),
                    "tx": container.get("tx"),
                    "processes": [
                        {"pid": item.pid, "name": item.name, "rss": item.rss} for item in members
                    ],
                }
            )
        self.previous = {(p.pid, p.started): p.cpu for p in processes.values() if p.cpu is not None}
        self.cgroup_cpu = current_cpu
        self.last = started
        return rows, owners


class ContainerRates:
    def __init__(self):
        self.at = 0
        self.previous: dict[str, tuple[object, int, int]] = {}
        self.rates: dict[str, tuple[float | None, float | None]] = {}

    def update(self, containers: list[dict], at: int) -> dict:
        if at != self.at:
            current = {
                item["id"]: (item["netns"], *item["traffic"])
                for item in containers
                if item.get("netns") and item.get("traffic")
            }
            self.rates = {}
            for key, (namespace, rx, tx) in current.items():
                prior = self.previous.get(key)
                if prior and namespace == prior[0]:
                    self.rates[key] = (
                        counter_rate(rx, prior[1], at - self.at),
                        counter_rate(tx, prior[2], at - self.at),
                    )
            self.previous, self.at = current, at
        return {
            f"docker:{item['id']}": {
                **item,
                **dict(zip(("rx", "tx"), self.rates.get(item["id"], (None, None)), strict=True)),
            }
            for item in containers
        }
