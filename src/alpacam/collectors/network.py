"""Interface inventory and counter deltas."""

import socket
import time
from pathlib import Path

import psutil

from alpacam.config import Config


def counter_rate(counter: int, previous: int, elapsed: float) -> float | None:
    if elapsed <= 0 or counter < previous:
        return None
    return (counter - previous) / elapsed


class NetworkCollector:
    def __init__(self, config: Config):
        self.selected = config.interfaces
        self.previous: dict[str, tuple[int, int]] = {}
        self.last = 0.0

    def collect(self) -> tuple[dict[str, object], dict[str, float | None]]:
        now = time.monotonic()
        counters = psutil.net_io_counters(pernic=True, nowrap=False)
        addresses = psutil.net_if_addrs()
        links = psutil.net_if_stats()
        rows = []
        selected_rx, selected_tx = [], []
        for name, counter in counters.items():
            if name == "lo" and name not in self.selected:
                continue
            rx, tx = None, None
            if name in self.previous:
                old_rx, old_tx = self.previous[name]
                rx = counter_rate(counter.bytes_recv, old_rx, now - self.last)
                tx = counter_rate(counter.bytes_sent, old_tx, now - self.last)
            selected = (
                name in self.selected
                if self.selected
                else (Path("/sys/class/net", name, "device").exists())
            )
            rows.append(
                {
                    "name": name,
                    "addresses": [
                        address.address
                        for address in addresses.get(name, [])
                        if address.family in (socket.AF_INET, socket.AF_INET6)
                    ],
                    "up": links[name].isup if name in links else None,
                    "selected": selected,
                    "received": counter.bytes_recv,
                    "sent": counter.bytes_sent,
                    "rx": rx,
                    "tx": tx,
                }
            )
            if selected:
                selected_rx.append((rx, counter.bytes_recv))
                selected_tx.append((tx, counter.bytes_sent))
        self.previous = {key: (val.bytes_recv, val.bytes_sent) for key, val in counters.items()}
        self.last = now

        def totals(values: list[tuple[float | None, int]]) -> tuple[float | None, int | None]:
            rates = [rate for rate, _ in values if rate is not None]
            return (
                sum(rates) if values and len(rates) == len(values) else None,
                sum(total for _, total in values) if values else None,
            )

        rx, received = totals(selected_rx)
        tx, sent = totals(selected_tx)
        return (
            {"interfaces": rows, "rx": rx, "tx": tx, "received": received, "sent": sent},
            {"rx": rx, "tx": tx},
        )
