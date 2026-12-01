# Metric sources and limits

| Metric | Source and meaning |
| --- | --- |
| CPU | Linux CPU time deltas through psutil. Host percentage is busy time across logical cores. I/O wait is counted as idle. Service CPU uses cgroup v2 `cpu.stat`, with sampled process CPU as fallback, and can exceed 100% when multiple logical cores are busy. |
| Memory | Host used memory is total minus available memory. Service memory uses cgroup v2 `memory.current` including cache, or the summed process RSS when that cgroup metric is unavailable. Summed RSS can count shared pages more than once. |
| Storage | Filesystem capacity for configured mounts, respecting reserved blocks in the reported utilization percentage. |
| Temperature | Kernel hardware sensor readings through psutil. The CPU card uses the hottest reading from recognized CPU sensor drivers. Other sensors appear in CPU details. |
| Network | Interface byte counter deltas divided by elapsed monotonic time. Totals show counters since interface initialization. Select interfaces carefully to avoid counting the same traffic at several layers. Docker traffic uses non-loopback counters for containers with a dedicated network namespace, if the optional facts exporter is enabled. |
| Services | systemd state plus cgroup membership, with process ancestry as a fallback. Docker cgroup IDs are detected without socket access. The host facts service adds container names, Docker state and published ports. Uptime is the Docker start time or the oldest visible related process where available. |
| Sockets | `ss` shows local bound TCP and UDP sockets and their live peers. Unconnected UDP binds appear as listeners. Ownership depends on Linux socket visibility. Optional host facts cover owner information for listeners plus Docker publications that can exist solely as NAT rules. |
| Exposure | Localhost, private and wildcard describe binds. Potential exposure means the bind could accept traffic beyond localhost. Confirmed LAN/public are operator-provided observations. AlpaCam does not test the internet, firewall paths or router port forwarding. |
| History | Raw numeric observations are consolidated into weighted five-minute averages after the raw retention window. The API returns bucket averages, so brief spikes may be smaller in history than in the live values. Initial deltas and unavailable metrics use N/A. |
| SSH | OpenSSH messages explicitly beginning with accepted login or failed authentication patterns. These counts reflect recorded events and the available log window. |
| Firewall / bans | The optional exporter reports live UFW status. A compatible local facts producer can supply a `blocked_ips` list of verified independent bans. Without such a source the dashboard shows N/A. AlpaCam has no blocking actions. |

## HTTP access logs

Use a dedicated `combined` log per site or the JSON fields below for shared Nginx access logs. Add the format inside the Nginx `http` block. If a site already overrides access logging, apply the format at the appropriate server or location level and preserve its other log directives.

```nginx
log_format alpacam escape=json
  '{"time":"$msec","host":"$host","client":"$remote_addr",'
  '"status":"$status","bytes":"$body_bytes_sent","duration":"$request_time"}';
access_log /var/log/nginx/alpacam.access.log alpacam;
```

In TOML, set `format = "nginx_json"` and `log_host` to the expected value of `host`. The `combined` format supplies status and response body bytes without a hostname or duration. Use `count_visitors = false` if the reported source is a shared intermediary address. That setting also disables the per-client burst rule for the site.

Requests count log records, including bots and repeated hits. Estimated visitors count distinct logged IP addresses across the selected period. Shared NAT can collapse many visitors to one address, and address rotation can count one visitor more than once. Active users require application session data. AlpaCam stores keyed hashes for distinct addresses and does not persist raw web requests or client addresses. Only trust a proxy-supplied client address after configuring trusted proxies in the access logger.

Response time is the mean of available Nginx request durations. Bytes count available log fields and exclude response headers for the supplied formats. Access probes report the status from the configured local HTTP origin and do not follow redirects.

Ingestion starts with the current readable file and stores its device, inode and byte offset. It catches up incrementally, resumes from the saved offset and attempts to drain a renamed file before opening its replacement. Compressed historical files are outside the ingestion window unless imported by another tool. Retention and historical windows use minute buckets. Logs may be incomplete while the collector catches up or when rotation and permission changes make data unavailable.

## Alerts

Threshold alerts use consecutive security intervals. HTTP and SSH bursts use approximately ten minutes of available events. Newly discovered listeners are flagged for one hour after the initial baseline. Previously running systemd and Docker services with observed processes can alert when they stop or disappear. Configured expected services can alert immediately when inactive. These rules produce informational signals for local review.

## Upstream references

- [Linux cgroup v2 counters](https://docs.kernel.org/admin-guide/cgroup-v2.html)
- [Nginx access log formats and variables](https://nginx.org/en/docs/http/ngx_http_log_module.html)
