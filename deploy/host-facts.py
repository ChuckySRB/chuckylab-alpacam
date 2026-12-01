#!/usr/bin/python3
"""Export a small local snapshot for the unprivileged AlpaCam service."""

import ipaddress
import json
import os
import re
import subprocess
import tempfile
import time
from collections import Counter
from pathlib import Path

DESTINATION = Path("/run/alpacam-facts/facts.json")
CONTAINER_ID = re.compile(r"[a-f0-9]{64}")
PID = re.compile(r'\("([^"]+)",pid=(\d+)')


def command(*args: str) -> str | None:
    try:
        result = subprocess.run(args, capture_output=True, text=True, check=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout


def firewall() -> str | None:
    if result := command("/usr/sbin/ufw", "status"):
        line = result.splitlines()[0]
        if line == "Status: active":
            return "UFW active"
        if line == "Status: inactive":
            return "UFW inactive"
    return None


def netns(pid: int) -> int | None:
    try:
        return Path(f"/proc/{pid}/ns/net").stat().st_ino
    except OSError:
        return None


def traffic(pid: int) -> tuple[int, int] | None:
    try:
        lines = Path(f"/proc/{pid}/net/dev").read_text().splitlines()[2:]
        rows = [
            values.split()
            for name, _, values in (line.partition(":") for line in lines)
            if name.strip() != "lo"
        ]
        if rows:
            return sum(int(row[0]) for row in rows), sum(int(row[8]) for row in rows)
    except (OSError, ValueError, IndexError):
        pass
    return None


def docker() -> tuple[list[dict], list[dict]]:
    if not Path("/run/docker.sock").exists():
        return [], []
    prefix = ("/usr/bin/docker", "--host", "unix:///run/docker.sock")
    result = command(*prefix, "ps", "-aq", "--no-trunc")
    ids = [item for item in (result or "").splitlines() if CONTAINER_ID.fullmatch(item)]
    if not ids:
        return [], []
    template = "{{.Id}}\t{{json .Name}}\t{{json .State}}\t{{json .NetworkSettings.Ports}}"
    # Select the fields at the source. Container environment and commands are never exported.
    containers, publications = [], []
    for index in range(0, len(ids), 64):
        result = command(
            *prefix,
            "inspect",
            "--type",
            "container",
            "--format",
            template,
            *ids[index : index + 64],
        )
        for line in (result or "").splitlines():
            key, name, state, ports = line.split("\t", 3)
            state = json.loads(state)
            pid = state.get("Pid", 0)
            containers.append(
                {
                    "id": key,
                    "name": json.loads(name).lstrip("/"),
                    "status": state["Status"],
                    "started_at": state.get("StartedAt"),
                    "pid": pid,
                    "netns": netns(pid) if pid else None,
                }
            )
            for endpoint, binds in (json.loads(ports) or {}).items():
                protocol = endpoint.split("/")[-1]
                if protocol not in {"tcp", "udp"}:
                    continue
                for binding in binds or []:
                    address = binding["HostIp"]
                    try:
                        address = str(ipaddress.ip_address(address))
                        port = int(binding["HostPort"])
                    except ValueError:
                        continue
                    publications.append(
                        {
                            "id": key,
                            "address": address,
                            "port": port,
                            "protocol": protocol,
                        }
                    )
    shared = Counter(item["netns"] for item in containers)
    host = netns(1)
    for item in containers:
        pid = item.pop("pid")
        namespace = item["netns"]
        if namespace and namespace != host and shared[namespace] == 1:
            item["traffic"] = traffic(pid)
        else:
            item["netns"] = None
    return containers, publications


def listeners() -> dict[str, dict]:
    output = command("/usr/bin/ss", "-H", "-n", "-l", "-t", "-u", "-p")
    result = {}
    for line in (output or "").splitlines():
        fields = line.split(maxsplit=6)
        if len(fields) != 7 or not (match := PID.search(fields[6])):
            continue
        address, _, port = fields[4].rpartition(":")
        if port.isdecimal():
            result[f"{fields[0]}:{address.strip('[]')}:{port}"] = {
                "pid": int(match[2]),
                "process": match[1],
            }
    return result


def main() -> None:
    containers, publications = docker()
    data = {
        "updated_at": int(time.time()),
        "firewall": firewall(),
        "containers": containers,
        "publications": publications,
        "listeners": listeners(),
    }
    with tempfile.NamedTemporaryFile(dir=DESTINATION.parent, delete=False, mode="w") as stream:
        path = Path(stream.name)
        try:
            json.dump(data, stream, separators=(",", ":"))
            stream.close()
            os.chmod(path, 0o640)
            os.chown(path, 0, DESTINATION.parent.stat().st_gid)
            path.replace(DESTINATION)
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
