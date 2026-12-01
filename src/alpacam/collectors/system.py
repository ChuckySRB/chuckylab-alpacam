"""Host resources read from psutil and kernel interfaces."""

import functools
import platform
import socket
import time
from typing import TypedDict

import psutil

from alpacam.config import Config


class Disk(TypedDict, total=False):
    mount: str
    used: int
    free: int
    total: int
    percent: float | None


@functools.cache
def identity() -> dict[str, object]:
    model = platform.processor()
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith(("model name", "Hardware")):
                    model = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    try:
        os_name = platform.freedesktop_os_release().get("PRETTY_NAME", platform.system())
    except OSError:
        os_name = platform.platform()
    return {
        "hostname": socket.gethostname(),
        "os": os_name,
        "cpu_model": model or None,
        "physical_cores": psutil.cpu_count(logical=False),
        "logical_cores": psutil.cpu_count(),
    }


def cpu_usage(before: dict[str, float], after: dict[str, float]) -> float | None:
    delta = {key: max(0, after[key] - before[key]) for key in before.keys() & after.keys()}
    total = sum(value for key, value in delta.items() if key not in {"guest", "guest_nice"})
    idle = delta.get("idle", 0) + delta.get("iowait", 0)
    return round(100 * (total - idle) / total, 1) if total else None


class SystemCollector:
    def __init__(self, config: Config):
        self.config = config
        self.previous: list[dict[str, float]] = []

    def collect(self) -> tuple[dict[str, object], dict[str, float | None]]:
        current = [
            psutil.cpu_times()._asdict(),
            *(core._asdict() for core in psutil.cpu_times(percpu=True)),
        ]
        measured = [cpu_usage(old, new) for old, new in zip(self.previous, current, strict=False)]
        cpu_now, cores = (measured[0], measured[1:]) if measured else (None, [])
        self.previous = current
        memory = psutil.virtual_memory()
        disks: list[Disk] = []
        for mount in self.config.mounts:
            try:
                usage = psutil.disk_usage(mount)
                disks.append(
                    {
                        "mount": mount,
                        "used": usage.used,
                        "free": usage.free,
                        "total": usage.total,
                        "percent": usage.percent,
                    }
                )
            except OSError:
                disks.append({"mount": mount, "percent": None})
        sensors = []
        readings = psutil.sensors_temperatures()
        for driver, entries in readings.items():
            for sensor in entries:
                sensors.append(
                    {
                        "driver": driver,
                        "label": sensor.label or driver,
                        "current": sensor.current,
                        "high": sensor.high,
                        "critical": sensor.critical,
                    }
                )
        cpu_drivers = {
            "coretemp",
            "k10temp",
            "zenpower",
            "cpu_thermal",
            "x86_pkg_temp",
            "soc_thermal",
        }
        temperature = (
            max(
                (
                    sensor.current
                    for driver, entries in readings.items()
                    if driver in cpu_drivers
                    for sensor in entries
                ),
                default=None,
            )
            if sensors
            else None
        )
        metrics = {
            "cpu": cpu_now,
            "ram": memory.percent,
            "disk": disks[0]["percent"] if disks else None,
            "temperature": temperature,
        }
        return (
            {
                **identity(),
                "hostname": self.config.server.hostname or identity()["hostname"],
                "uptime": max(0, int(time.time() - psutil.boot_time())),
                "cpu": cpu_now,
                "cores": cores,
                "ram": {
                    "used": memory.total - memory.available,
                    "available": memory.available,
                    "total": memory.total,
                    "percent": memory.percent,
                },
                "disks": disks,
                "temperature": temperature,
                "sensors": sensors,
            },
            metrics,
        )
