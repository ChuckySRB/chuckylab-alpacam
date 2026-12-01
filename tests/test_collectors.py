import time
from datetime import datetime

import pytest

from alpacam.collectors import services
from alpacam.collectors.logs import WebCollector, parse_access, parse_ssh, read_batch
from alpacam.collectors.network import counter_rate
from alpacam.collectors.ports import classify_bind, parse_sockets
from alpacam.collectors.services import ContainerRates, Process, ServicesCollector, classify_cgroup
from alpacam.collectors.system import cpu_usage
from alpacam.config import Config, Site
from alpacam.store import Store


def test_cpu_and_network_deltas():
    assert (
        cpu_usage({"user": 0, "idle": 0, "guest": 0}, {"user": 20, "idle": 80, "guest": 5}) == 20.0
    )
    assert cpu_usage({"idle": 4}, {"idle": 4}) is None
    assert counter_rate(250, 100, 3) == 50
    assert counter_rate(20, 100, 3) is None
    assert counter_rate(20, 10, 0) is None


def test_group_cgroup_and_related_processes(monkeypatch):
    docker = "a" * 64
    assert classify_cgroup(f"/system.slice/docker-{docker}.scope/sub") == (
        f"docker:{docker}",
        f"/system.slice/docker-{docker}.scope",
    )
    assert classify_cgroup("/docker/" + docker) == (f"docker:{docker}", f"/docker/{docker}")
    assert classify_cgroup(
        "/user.slice/user-1000.slice/user@1000.service/app.slice/demo.service"
    ) == (
        "systemd:user-1000.slice:demo.service",
        "/user.slice/user-1000.slice/user@1000.service/app.slice/demo.service",
    )
    root = Process(100, 1, "example", 10, 2, 4096, "/system.slice/alpacam-test.service")
    worker = Process(101, 100, "worker", 11, 1, 1024, None)
    unrelated = Process(102, 1, "example", 12, 0, 4096, None)
    collector = ServicesCollector(Config())
    monkeypatch.setattr(
        collector, "inventory", lambda: {p.pid: p for p in (root, worker, unrelated)}
    )
    monkeypatch.setattr(services, "units", lambda: {"systemd:alpacam-test.service": "active"})
    first, owners = collector.collect({})
    service = next(row for row in first if row["id"] == "systemd:alpacam-test.service")
    assert service["cpu"] is None
    assert service["memory"] == 5120
    assert owners == {100: service["id"], 101: service["id"], 102: "process:example:102"}
    root.cpu = 3
    collector.last -= 2
    second, _ = collector.collect({})
    assert next(row["cpu"] for row in second if row["id"] == service["id"]) == pytest.approx(
        50, abs=1
    )


def test_container_rates_are_namespace_scoped():
    rates = ContainerRates()
    first = [{"id": "one", "netns": 9, "traffic": [200, 100]}]
    assert rates.update(first, 10)["docker:one"]["rx"] is None
    second = [{"id": "one", "netns": 9, "traffic": [300, 150]}]
    assert rates.update(second, 20)["docker:one"]["tx"] == 5
    assert rates.update(second, 20)["docker:one"]["rx"] == 10
    recycled = [{"id": "one", "netns": 10, "traffic": [500, 500]}]
    assert rates.update(recycled, 30)["docker:one"]["rx"] is None


def test_socket_bindings_and_attribution():
    rows = parse_sockets(
        'tcp LISTEN 0 20 [::1]:443 [::]:* users:(("example",pid=44,fd=5))\n'
        "udp UNCONN 0 0 0.0.0.0:53 0.0.0.0:*\n"
        "tcp ESTAB 0 0 192.0.2.3:5051 198.51.100.1:443",
        {44: "systemd:example.service"},
    )
    assert rows[0]["service"] == "systemd:example.service"
    assert rows[0]["reachability"] == "Local bind"
    assert rows[1]["listening"] and rows[1]["reachability"] == "Potential exposure"
    assert not rows[2]["listening"] and rows[2]["remote"] == "198.51.100.1:443"
    assert classify_bind("192.168.1.8") == ("LAN / private", "Unknown")
    assert classify_bind("203.0.113.7") == ("Non-local", "Potential exposure")


def test_log_parsers():
    assert parse_access(
        '192.0.2.1 - - [01/Jan/2026:12:00:00 +0000] "GET / HTTP/1.1" 200 40 "-" "-”',
        "combined",
    ) == (1767268800, "192.0.2.1", 200, 40, None, None)
    assert parse_access(
        '{"time":"1767268800","client":"192.0.2.1","status":"503",'
        '"bytes":"-","duration":"0.028","host":"app.example.test"}',
        "nginx_json",
    ) == (1767268800, "192.0.2.1", 503, None, 28, "app.example.test")
    assert parse_access('{"time": "NaN"}', "nginx_json") is None
    assert parse_ssh(
        "2026-01-01T12:00:00+00:00 host sshd[123]: Failed password for user",
        datetime(2026, 1, 1),
    ) == (1767268800, "failed")
    assert parse_ssh(
        "2026-01-01T12:00:00+00:00 host sshd-session[123]: Accepted publickey for user",
        datetime(2026, 1, 1),
    ) == (1767268800, "accepted")


def test_incremental_ingestion_partial_line_and_rotation(tmp_path):
    current = tmp_path / "access.log"
    stamp = int(time.time())
    current.write_text(
        f'{{"time":{stamp},"client":"192.0.2.1","status":200,"bytes":20,"host":"first"}}\n'
    )
    store = Store(tmp_path / "state.sqlite3")
    config = Config(
        sites={
            "one": Site(name="One", log=current, format="nginx_json", log_host="first"),
            "two": Site(name="Two", log=current, format="nginx_json", log_host="second"),
        }
    )
    collector = WebCollector(config, store)
    collector.collect()
    with current.open("a") as handle:
        handle.write(f'{{"time":{stamp},"client":"192.0.2.1","status":404,"host":"first"}}')
    collector.collect()
    assert store.web_summary("one", stamp - 60, 60)["requests"] == 1
    with current.open("a") as handle:
        handle.write("\n")
    current.rename(tmp_path / "access.log.1")
    current.write_text(f'{{"time":{stamp},"client":"192.0.2.2","status":201,"host":"second"}}\n')
    collector.collect()
    collector.collect()
    collector.collect()
    summary = store.web_summary("one", stamp - 60, 60)
    assert (summary["requests"], summary["visitors"], summary["4xx"], summary["bytes"]) == (
        2,
        1,
        1,
        20,
    )
    assert store.web_summary("two", stamp - 60, 60)["requests"] == 1


def test_large_incomplete_record_waits_for_newline(tmp_path):
    path = tmp_path / "access.log"
    path.write_bytes(b"some text")
    cursor, rows = read_batch(path, None)
    assert cursor[2] == 0 and rows == []
