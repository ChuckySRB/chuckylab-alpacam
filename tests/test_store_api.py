import time

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from alpacam.app import create_app
from alpacam.config import Config, Server, Site
from alpacam.store import Store


def test_rollups_remain_weighted_across_repeated_maintenance(tmp_path):
    store = Store(tmp_path / "history.sqlite3")
    now = int(time.time()) // 300 * 300
    then = now - 60 * 60 - 300
    store.samples(
        [
            ("host", "cpu", then, 10),
            ("host", "cpu", then + 3, 20),
            ("host", "cpu", then + 6, 30),
            ("host", "cpu", then + 302, 100),
            ("host", "cpu", now - 3, 50),
            ("host", "cpu", now - 31 * 86400, 80),
        ]
    )
    store.prune(now, 1, 30, 30)
    store.prune(now, 1, 30, 30)
    old = next(
        item for item in store.history("host", 86400, 600) if item["bucket"] == then // 600 * 600
    )
    expected = 40 if then // 600 == (then + 302) // 600 else 20
    assert old["value"] == expected
    assert len(store.history("host", 3 * 86400, 300)) == 3
    assert len(store.history("host", 40 * 86400, 300)) == 3


def test_new_ports_and_alert_resolution(tmp_path):
    store = Store(tmp_path / "history.sqlite3")
    assert store.port_times(["old"], 10) == {"old": 0}
    assert store.port_times(["old", "new"], 20) == {"old": 0, "new": 20}
    assert store.port_times(["old"], 30) == {"old": 0}
    assert store.port_times(["new"], 40) == {"new": 20}
    store.update_alerts([("cpu", "Critical", "High CPU")], 110)
    store.update_alerts([], 120)
    assert not store.alerts()[0]["active"]
    store.update_alerts([("cpu", "Critical", "High CPU")], 130)
    assert store.alerts()[0]["first"] == 130


def test_public_clients_and_rebinding_hosts_are_rejected(tmp_path):
    app = create_app(Config(server=Server(database=tmp_path / "state.sqlite3")))
    with TestClient(app, base_url="http://localhost", client=("127.0.0.1", 5001)) as client:
        response = client.get("/api/health")
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert client.get("/api/health", headers={"Host": "attacker.example"}).status_code == 400
        assert client.get("/api/health", headers={"Host": "[::1]:8765"}).status_code == 200
        assert client.post("/api/health").status_code == 405
    with TestClient(app, base_url="http://localhost", client=("203.0.113.9", 5001)) as client:
        assert (
            client.get("/api/health", headers={"X-Forwarded-For": "127.0.0.1"}).status_code == 403
        )


def test_config_refuses_public_bind_and_ambiguous_logs():
    with pytest.raises(ValidationError):
        Server(bind="0.0.0.0")
    with pytest.raises(ValidationError):
        Server(allowed_networks=["0.0.0.0/0"])
    with pytest.raises(ValidationError):
        Site(name="external", probe="http://192.0.2.9/")
    with pytest.raises(ValidationError):
        Config(sites={"a": Site(name="A", log="/log"), "b": Site(name="B", log="/log")})
