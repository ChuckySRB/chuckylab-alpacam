# AlpaCam — ChuckyLab Observation System

AlpaCam is a self-hosted, read-only dashboard for one Linux server. It serves the interface, fonts, icons, and API from one port. Collectors run independently of browser requests and keep recent observations in SQLite.

**ChuckyLab Infrastructure Gadget #001**  
*Every worldline needs an observer.*

## What it shows

| View | Observations |
| --- | --- |
| Overview | Host identity and uptime, CPU and logical cores, memory, storage, temperature, network rates, listeners and alerts |
| Services | systemd units, Docker containers and related processes, resource history, socket ownership and configured URLs |
| Network & Ports | Interface addresses and counters, TCP and UDP sockets, bind scope, new listeners and operator-supplied reachability |
| Web Traffic | Local probes and access-log statistics for 1 hour, 24 hours, 7 days and 30 days |
| Security | SSH outcomes, local firewall observations and configurable informational alerts |

## Quick start

Use Linux with Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), [Bun](https://bun.sh/), and `ss` from `iproute2`. systemd and a unified cgroup v2 hierarchy provide the most complete service inventory.

```bash
git clone https://github.com/ChuckySRB/chuckylab-alpacam.git
cd chuckylab-alpacam
uv sync --locked
(cd frontend && bun install --frozen-lockfile && bun run build)
uv run alpacam
```

Open `http://127.0.0.1:8765`. The default bind is loopback. For LAN access, copy [config.example.toml](config.example.toml) to `config.toml`, set a specific LAN address, list the permitted client subnets and exact Host names, and launch with `ALPACAM_CONFIG=config.toml uv run alpacam`.

## Configuration

- **Host** — Set `mounts` to the filesystems you want observed. The first mount is the Overview storage card. Set `interfaces` to the network interfaces included in throughput and totals. The default uses interfaces backed by a device in sysfs.
- **Services** — Use the service ID from its detail link as the key under `services`. Override the name, set a group and URLs, or set `expected = true` to always alert if that service is inactive. Discovery runs continuously. Changes to the TOML take effect on restart.
- **Sites** — Assign a dedicated combined access log to one site, or use JSON `log_host` entries to attribute a shared log. A shared combined log can be registered as one aggregate source. Configure an optional local HTTP probe independently of the log.
- **Security** — Tune thresholds in `rules`. Zero disables the corresponding rule. Configure `auth_log` to use a readable OpenSSH syslog file, or omit it to read the SSH systemd journal. Set `proxy_routes` and `reachability` to observations verified outside AlpaCam.
- **History** — Set collection intervals and retention in the example file. Retention is by age. A busy access log or unusually large service inventory requires more disk space.

See [metric sources and limits](METRICS.md) for the JSON log format and definitions.

## Systemd deployment

The included unit runs the web process as an unprivileged `alpacam` user. The optional facts timer uses a separate privileged, read-only collector to export UFW status, listener ownership and selected Docker metadata to a group-readable file. The web process does not use the Docker socket.

Build the production files as your normal user. The example uses the system Python and assumes a clean `/opt/alpacam` installation.

```bash
(cd frontend && bun install --frozen-lockfile && bun run build)
stage="$(mktemp -d)"
UV_PROJECT_ENVIRONMENT="$stage/.venv" UV_VENV_RELOCATABLE=1 \
  uv sync --locked --no-dev --no-editable --python /usr/bin/python3
sudo useradd --system --no-create-home --shell /usr/sbin/nologin alpacam
sudo install -d /opt/alpacam/frontend /etc/alpacam
sudo cp -a "$stage/.venv" /opt/alpacam/
sudo cp -a frontend/dist /opt/alpacam/frontend/
sudo chown -hR root:root /opt/alpacam
sudo chmod -R go-w /opt/alpacam
sudo install -o root -g alpacam -m 0640 config.example.toml /etc/alpacam/config.toml
sudoedit /etc/alpacam/config.toml
sudo install -m 0644 deploy/alpacam.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now alpacam.service
```

Before starting the unit, set `database = "/var/lib/alpacam/alpacam.sqlite3"` and choose the bind and client allowlist. Grant the service account read access to configured logs and ensure the permission survives rotation. For journald access, use an appropriate local journald reader group or use a dedicated SSH log instead.

To enable host facts, set `facts_file = "/run/alpacam-facts/facts.json"` in the TOML, then install the exporter and timer.

```bash
sudo install -D -m 0755 deploy/host-facts.py /usr/local/libexec/alpacam-host-facts
sudo install -m 0644 deploy/alpacam-facts.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now alpacam-facts.timer
sudo systemctl start alpacam-facts.service
sudo systemctl restart alpacam.service
```

Treat the permitted LAN as trusted. It can read process names, endpoints, and other host observations. With a LAN bind, scope inbound firewall access to the intended interface and subnet. Keep the port out of router forwards, public proxies, and tunnels. The application checks the socket peer address and the exact Host header. If NAT or a proxy rewrites the peer to an allowed address, the upstream boundary must enforce the original source policy.

Verify the active service and the interface with `systemctl is-enabled alpacam.service`, `systemctl status alpacam.service` and `ss -lnt`. From an authorized LAN device, check that the dashboard and `/api/health` load. Verify that a device outside the authorized subnet cannot access the dashboard. For a local name such as `alpacam.home.arpa`, configure your LAN DNS and include the name in `allowed_hosts`.

## Development

```bash
uv run pytest
uv run ruff check
uv run ruff format --check
uv run ty check
(cd frontend && bun run lint && bun run typecheck && bun run build)
```

Run `uv run alpacam` and `cd frontend && bun run dev` for development. Vite proxies API calls to the default local backend.

Collectors in `src/alpacam/collectors/` read Linux interfaces and logs. The scheduler in `runtime.py` updates the latest snapshots and writes historical samples through `store.py`. FastAPI exposes read-only snapshots, history, traffic and health. The React client polls those endpoints and uses the same origin for every resource.
