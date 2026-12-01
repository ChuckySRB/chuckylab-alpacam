"""Socket inventory from ss, with conservative exposure labels."""

import ipaddress
import re
import subprocess
from typing import TypedDict

from alpacam.config import local_address

PID = re.compile(r'\("([^"]+)",pid=(\d+)')


class SocketRow(TypedDict):
    protocol: str
    state: str
    address: str
    port: int
    remote: str | None
    listening: bool
    scope: str
    reachability: str
    pid: int | None
    process: str | None
    service: str | None
    source: str
    key: str
    first_seen: int | None
    new: bool


def classify_bind(address: str) -> tuple[str, str]:
    if address in {"*", "0.0.0.0", "::"}:
        return "Wildcard", "Potential exposure"
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return "Unknown", "Unknown"
    if ip.is_loopback or (
        isinstance(ip, ipaddress.IPv6Address)
        and ip.ipv4_mapped is not None
        and ip.ipv4_mapped.is_loopback
    ):
        return "Localhost", "Local bind"
    if local_address(ip):
        return "LAN / private", "Unknown"
    return "Non-local", "Potential exposure"


def socket_row(
    protocol: str,
    state: str,
    address: str,
    port: int,
    remote: str | None,
    listening: bool,
    source: str = "Socket",
    service: str | None = None,
) -> SocketRow:
    scope, reachability = classify_bind(address)
    return {
        "protocol": protocol,
        "state": state,
        "address": address,
        "port": port,
        "remote": remote,
        "listening": listening,
        "scope": scope,
        "reachability": reachability,
        "pid": None,
        "process": None,
        "service": service,
        "source": source,
        "key": f"{protocol}:{address}:{port}",
        "first_seen": None,
        "new": False,
    }


def parse_sockets(output: str, owners: dict[int, str]) -> list[SocketRow]:
    rows = []
    for line in output.splitlines():
        parts = line.split(maxsplit=6)
        if len(parts) < 6:
            continue
        protocol, state, _, _, endpoint, remote, *info = parts
        address, _, port = endpoint.rpartition(":")
        if not port.isdecimal():
            continue
        listening = state == "LISTEN" or (protocol == "udp" and state == "UNCONN")
        row = socket_row(
            protocol,
            state,
            address.strip("[]"),
            int(port),
            None if listening else remote,
            listening,
        )
        if info and (match := PID.search(info[0])):
            process, pid_text = match.groups()
            pid = int(pid_text)
            row.update(process=process, pid=pid, service=owners.get(pid))
        rows.append(row)
    return rows


def collect_ports(owners: dict[int, str]) -> list[SocketRow]:
    result = subprocess.run(
        ["ss", "-H", "-n", "-a", "-t", "-u", "-p"],
        capture_output=True,
        text=True,
        timeout=4,
        check=True,
    )
    return parse_sockets(result.stdout, owners)
