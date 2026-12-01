"""Validated local configuration."""

import ipaddress
import os
import tomllib
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Server(Options):
    bind: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1024, le=65535)
    allowed_networks: list[str] = ["127.0.0.0/8", "::1/128"]
    allowed_hosts: list[str] = ["localhost", "127.0.0.1", "::1"]
    database: Path = Path("alpacam.sqlite3")
    frontend: Path = Path("frontend/dist")
    hostname: str | None = None

    @field_validator("bind")
    @classmethod
    def validate_bind(cls, value: str) -> str:
        address = ipaddress.ip_address(value)
        if address.is_unspecified or not local_address(address):
            raise ValueError("bind must be a specific loopback, private or link-local address")
        return value

    @field_validator("allowed_networks")
    @classmethod
    def validate_networks(cls, values: list[str]) -> list[str]:
        local = tuple(
            map(
                ipaddress.ip_network,
                (
                    "127.0.0.0/8",
                    "10.0.0.0/8",
                    "172.16.0.0/12",
                    "192.168.0.0/16",
                    "169.254.0.0/16",
                    "::1/128",
                    "fc00::/7",
                    "fe80::/10",
                ),
            )
        )
        for value in values:
            network = ipaddress.ip_network(value)
            if not any(
                network.network_address in item and network.broadcast_address in item
                for item in local
            ):
                raise ValueError("allowed_networks must be contained in local address ranges")
        return values

    @model_validator(mode="after")
    def validate_host(self) -> "Server":
        if self.bind not in self.allowed_hosts:
            raise ValueError("allowed_hosts must include bind")
        if any(not host or "*" in host for host in self.allowed_hosts):
            raise ValueError("allowed_hosts must contain exact hostnames or addresses")
        return self


def local_address(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        address.is_loopback
        or address.is_link_local
        or (
            isinstance(address, ipaddress.IPv4Address)
            and any(
                address in ipaddress.IPv4Network(network)
                for network in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
            )
        )
        or (
            isinstance(address, ipaddress.IPv6Address)
            and address in ipaddress.IPv6Network("fc00::/7")
        )
    )


class Intervals(Options):
    system: int = Field(default=3, ge=1, le=60)
    network: int = Field(default=3, ge=1, le=60)
    services: int = Field(default=12, ge=3, le=300)
    ports: int = Field(default=12, ge=3, le=300)
    web: int = Field(default=10, ge=3, le=300)
    security: int = Field(default=30, ge=5, le=300)


class Retention(Options):
    raw_hours: int = Field(default=24, ge=1, le=168)
    history_days: int = Field(default=30, ge=7, le=365)
    web_days: int = Field(default=30, ge=30, le=365)


class ServiceOverride(Options):
    name: str | None = None
    group: str | None = None
    urls: list[str] = []
    expected: bool = False

    @field_validator("urls")
    @classmethod
    def validate_urls(cls, values: list[str]) -> list[str]:
        if any(
            urlsplit(url).scheme not in {"http", "https"} or not urlsplit(url).hostname
            for url in values
        ):
            raise ValueError("urls must be HTTP(S) URLs")
        return values


class Site(Options):
    name: str
    domain: str | None = None
    log: Path | None = None
    format: str = Field(default="combined", pattern="^(combined|nginx_json)$")
    log_host: str | None = None
    probe: str | None = None
    probe_host: str | None = None
    count_visitors: bool = True

    @field_validator("probe")
    @classmethod
    def validate_probe(cls, value: str | None) -> str | None:
        if value:
            url = urlsplit(value)
            if (
                url.scheme != "http"
                or not url.hostname
                or url.username is not None
                or not local_address(ipaddress.ip_address(url.hostname))
            ):
                raise ValueError("probe must be HTTP on a local numeric address")
        return value


class Rules(Options):
    cpu_percent: float = Field(default=95, ge=0, le=100)
    ram_percent: float = Field(default=92, ge=0, le=100)
    disk_percent: float = Field(default=90, ge=0, le=100)
    temperature_c: float = 85
    network_spike_bytes_per_second: int = Field(default=62_500_000, ge=0)
    http_requests_per_client_10m: int = Field(default=600, ge=0)
    ssh_failed_10m: int = Field(default=20, ge=0)
    consecutive_samples: int = Field(default=2, ge=1, le=30)


class Config(Options):
    server: Server = Field(default_factory=Server)
    intervals: Intervals = Field(default_factory=Intervals)
    retention: Retention = Field(default_factory=Retention)
    rules: Rules = Field(default_factory=Rules)
    interfaces: list[str] = []
    mounts: list[str] = ["/"]
    services: dict[str, ServiceOverride] = {}
    sites: dict[str, Site] = {}
    facts_file: Path | None = None
    auth_log: Path | None = None
    proxy_routes: list[str] = []
    reachability: dict[str, Literal["Confirmed LAN", "Confirmed public"]] = {}

    @model_validator(mode="after")
    def validate_sources(self) -> "Config":
        logs: dict[Path, list[Site]] = {}
        for site in self.sites.values():
            if site.log:
                logs.setdefault(site.log.resolve(), []).append(site)
        for sites in logs.values():
            formats = {site.format for site in sites}
            hosts = {site.log_host for site in sites}
            if (
                len(formats) != 1
                or len(hosts) != len(sites)
                or (None in hosts and len(hosts) != 1)
                or (formats == {"combined"} and hosts != {None})
            ):
                raise ValueError("shared logs require nginx_json and distinct log_host values")
        return self


def load_config() -> Config:
    path = os.environ.get("ALPACAM_CONFIG")
    if not path:
        return Config()
    with Path(path).open("rb") as handle:
        return Config.model_validate(tomllib.load(handle))
