export type Period = '1h' | '24h' | '7d' | '30d';
export type Point = { ts: number; [key: string]: number | null };
export type Metric = { bucket: number; metric: string; value: number };
export type Socket = {
  key: string; protocol: string; address: string; port: number; remote: string | null;
  listening: boolean; scope: string; reachability: string; pid: number | null;
  process: string | null; service: string | null; source: string; state: string; new: boolean;
};
export type Service = {
  id: string; name: string; kind: string; status: string; group: string | null; urls: string[];
  cpu: number | null; memory: number | null; uptime: number | null; ports: Socket[];
  rx: number | null; tx: number | null; processes: { pid: number; name: string; rss: number | null }[];
};
export type Site = {
  id: string; name: string; domain?: string; status?: string; code?: number;
  log_status?: string; requests?: number; visitors?: number | null; latency_ms?: number | null;
  bytes?: number | null; '2xx'?: number; '3xx'?: number; '4xx'?: number; '5xx'?: number;
  history?: Point[];
};
export type Alert = { key: string; level: string; message: string; first: number; last: number; active: number };
type Interface = {
  name: string; addresses: string[]; up: boolean | null; selected: boolean;
  received: number; sent: number; rx: number | null; tx: number | null;
};
export type Snapshot = {
  now: number;
  counts: { services: number | null; listeners: number | null; alerts: number | null };
  system?: {
    hostname: string; os: string; uptime: number; cpu: number | null; cores: (number | null)[];
    cpu_model: string | null; physical_cores: number | null; logical_cores: number | null;
    ram: { used: number; available: number; total: number; percent: number };
    disks: { mount: string; used?: number; free?: number; total?: number; percent: number | null }[];
    temperature: number | null;
    sensors: { driver: string; label: string; current: number; high: number | null; critical: number | null }[];
  };
  network?: { rx: number | null; tx: number | null; received: number | null; sent: number | null; interfaces: Interface[] };
  services: Service[]; ports?: Socket[];
  security?: {
    ssh_source: string; ssh_24h: { failed?: number; accepted?: number }; firewall?: string | null;
    blocked_ips?: string[] | null; proxy?: string[] | null; alerts: Alert[];
  };
  health: Record<string, { ok: boolean; at: number }>;
};

export const isActive = (status: string) => ['active', 'running', 'reloading'].includes(status);
export const number = (value?: number | null, digits = 0) =>
  value == null ? 'N/A' : value.toLocaleString(undefined, { maximumFractionDigits: digits });
export const percent = (value?: number | null) => value == null ? 'N/A' : `${number(value, 1)}%`;
export const bytes = (value?: number | null, rate = false) => {
  if (value == null) return 'N/A';
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'];
  const scale = Math.min(units.length - 1, Math.floor(Math.log(Math.max(1, value)) / Math.log(1024)));
  return `${number(value / 1024 ** scale, scale ? 1 : 0)} ${units[scale]}${rate ? '/s' : ''}`;
};
export const duration = (seconds?: number | null) => {
  if (seconds == null) return 'N/A';
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor(seconds / 3600) % 24;
  const mins = Math.floor(seconds / 60) % 60;
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${mins}m`;
  return mins ? `${mins}m` : `${seconds}s`;
};
export const clock = (ts: number) => new Date(ts * 1000).toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
export const date = (ts: number) => new Date(ts * 1000).toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
export const bind = (address: string, port: number) => address.includes(':') ? `[${address}]:${port}` : `${address}:${port}`;

export function points(metrics: Metric[]) {
  const buckets = new Map<number, Point>();
  for (const { bucket, metric, value } of metrics) {
    const point = buckets.get(bucket) ?? { ts: bucket };
    point[metric] = value;
    buckets.set(bucket, point);
  }
  return [...buckets.values()];
}
