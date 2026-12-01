"""Read-only HTTP API and local dashboard."""

import asyncio
import ipaddress
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Literal

import uvicorn
from fastapi import FastAPI, HTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import PlainTextResponse
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from alpacam.config import Config, load_config
from alpacam.runtime import Runtime

Period = Literal["1h", "24h", "7d", "30d"]
PERIODS: dict[str, tuple[int, int]] = {
    "1h": (3600, 15),
    "24h": (86400, 300),
    "7d": (604800, 3600),
    "30d": (2592000, 14400),
}


class LocalClients:
    def __init__(self, app: ASGIApp, networks: list[str]):
        self.app = app
        self.networks = tuple(ipaddress.ip_network(network) for network in networks)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            client = scope.get("client")
            if not client or not self.allowed(client[0]):
                await PlainTextResponse("Forbidden", status_code=403)(scope, receive, send)
                return

        async def headers(message):
            if message["type"] == "http.response.start":
                message["headers"] = [
                    *message.get("headers", []),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                    (
                        b"content-security-policy",
                        b"default-src 'self'; style-src 'self' 'unsafe-inline'; "
                        b"img-src 'self' data:; frame-ancestors 'none'; "
                        b"base-uri 'none'; form-action 'none'",
                    ),
                ]
                if scope.get("path", "").startswith("/api/"):
                    message["headers"].append((b"cache-control", b"no-store"))
            await send(message)

        await self.app(scope, receive, headers)

    def allowed(self, host: str) -> bool:
        try:
            ip = ipaddress.ip_address(host)
            if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
                ip = ip.ipv4_mapped
            return any(ip in network for network in self.networks)
        except ValueError:
            return False


class ExactHosts(TrustedHostMiddleware):
    """Starlette's default Host splitter does not handle literal IPv6 hosts."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        values = [
            value.decode("latin-1").lower() for key, value in scope["headers"] if key == b"host"
        ]
        host = values[0] if len(values) == 1 else ""
        if host.startswith("[") and "]" in host:
            host, _, tail = host[1:].partition("]")
            if tail and not (tail.startswith(":") and tail[1:].isdigit()):
                host = ""
        elif ":" in host:
            host, _, port = host.partition(":")
            if not port.isdigit():
                host = ""
        if host not in self.allowed_hosts:
            await PlainTextResponse("Invalid host", status_code=400)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def create_app(config: Config) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        runtime = Runtime(config)
        app.state.runtime = runtime
        tasks = runtime.tasks()
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    app = FastAPI(
        title="AlpaCam", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan
    )
    app.add_middleware(
        ExactHosts, allowed_hosts=[host.lower() for host in config.server.allowed_hosts]
    )
    app.add_middleware(LocalClients, networks=config.server.allowed_networks)

    def runtime() -> Runtime:
        return app.state.runtime

    @app.get("/api/snapshot")
    def snapshot(summary: bool = False):
        return runtime().snapshot(summary)

    @app.get("/api/history")
    def history(scope: str = "host", period: Period = "1h"):
        instance = runtime()
        if scope not in {"host", "network"} and not any(
            item["id"] == scope for item in instance.state.get("services", [])
        ):
            raise HTTPException(404, "Unknown series")
        return instance.store.history(scope, *PERIODS[period])

    @app.get("/api/web")
    def websites(period: Period = "24h"):
        seconds, step = PERIODS[period]
        return runtime().sites(seconds, max(60, step))

    @app.get("/api/health")
    def health():
        instance = runtime()
        return {"status": "ready", "collectors": instance.health.copy()}

    if config.server.frontend.is_dir():
        app.mount("/", StaticFiles(directory=config.server.frontend, html=True), name="dashboard")
    return app


def main() -> None:
    os.umask(0o077)
    config = load_config()
    uvicorn.run(
        create_app(config),
        host=config.server.bind,
        port=config.server.port,
        proxy_headers=False,
        access_log=False,
        server_header=False,
        ws="none",
    )


if __name__ == "__main__":
    main()
