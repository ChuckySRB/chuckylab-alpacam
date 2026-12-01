import { StrictMode, useEffect, useMemo, useState, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Activity, ArrowDown, ArrowUp, Box, ChartNoAxesCombined, ChevronRight, CircleHelp, Cpu,
  Gauge, HardDrive, LayoutDashboard, MemoryStick, Network, RadioTower, Search, Server,
  ShieldCheck, Thermometer, Wifi,
} from 'lucide-react';
import {
  Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { bind, bytes, clock, date, duration, isActive, number, percent, points } from './model';
import type { Alert, Metric, Period, Point, Service, Site, Snapshot, Socket } from './model';
import '@fontsource/space-grotesk/latin-400.css';
import '@fontsource/space-grotesk/latin-500.css';
import '@fontsource/space-grotesk/latin-600.css';
import '@fontsource/space-grotesk/latin-700.css';
import '@fontsource/ibm-plex-mono/latin-400.css';
import '@fontsource/ibm-plex-mono/latin-500.css';
import './style.css';

const tabs = [
  { id: 'overview', title: 'Overview', Icon: LayoutDashboard },
  { id: 'services', title: 'Services', Icon: Box },
  { id: 'network', title: 'Network & Ports', Icon: Network },
  { id: 'web', title: 'Web Traffic', Icon: ChartNoAxesCombined },
  { id: 'security', title: 'Security', Icon: ShieldCheck },
] as const;

type Section = typeof tabs[number]['id'];
const empty: Metric[] = [];
const aqua = '#67ddca';
const violet = '#a797f2';
const amber = '#f0bc76';
const periods: Period[] = ['1h', '24h', '7d', '30d'];

function usePoll<T>(url: string | null, delay: number) {
  const [state, setState] = useState<{ url: string; data?: T; error: boolean }>();
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const response = await fetch(url!, { signal: controller.signal, cache: 'no-store' });
        if (!response.ok) throw new Error(String(response.status));
        const data = await response.json() as T;
        if (!controller.signal.aborted) setState({ url: url!, data, error: false });
      } catch {
        if (!controller.signal.aborted) {
          setState(old => ({ url: url!, data: old?.url === url ? old.data : undefined, error: true }));
        }
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(read, delay);
      }
    }
    void read();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [url, delay]);
  return state?.url === url ? state : undefined;
}

function PeriodPicker({ value, set }: { value: Period; set: (period: Period) => void }) {
  return <div className="periods" aria-label="Time range">{periods.map(period =>
    <button key={period} className={period === value ? 'selected' : ''} aria-pressed={period === value} onClick={() => set(period)}>{period}</button>
  )}</div>;
}

function Panel({ title, icon, action, children, className = '' }: {
  title: string; icon?: ReactNode; action?: ReactNode; children: ReactNode; className?: string;
}) {
  return <section className={`panel ${className}`}>
    <div className="panel-heading"><h2>{icon}{title}</h2>{action}</div>{children}
  </section>;
}

function Empty({ children = 'No observations in this view.' }: { children?: ReactNode }) {
  return <div className="empty"><CircleHelp size={16} />{children}</div>;
}

function Badge({ text, tone = 'neutral' }: { text: string; tone?: string }) {
  return <span className={`badge ${tone}`}><span />{text}</span>;
}

function Chart({ data, lines, name, spark = false, period = '1h', format = number }: {
  data: Point[]; lines: { key: string; label: string; color: string }[]; name: string;
  spark?: boolean; period?: Period; format?: (value: number) => string;
}) {
  if (data.length < 2) return spark
    ? <div className="spark spark-empty" />
    : <Empty>{data.length === 1 ? 'Waiting for more samples.' : 'No samples for this period.'}</Empty>;
  const labelTime = period === '7d' || period === '30d' ? date : clock;
  return <div className={spark ? 'spark' : 'chart'} role="img" aria-label={name}>
    <ResponsiveContainer width="100%" height="100%">
      <AreaChart data={data} margin={spark ? { top: 4, bottom: 1, left: 0, right: 0 } : { top: 14, bottom: 0, left: 0, right: 14 }}>
        <defs>{lines.map(line => <linearGradient key={line.key} id={`${name}-${line.key}`} x1="0" x2="0" y1="0" y2="1">
          <stop offset="0%" stopColor={line.color} stopOpacity={spark ? .24 : .29} />
          <stop offset="100%" stopColor={line.color} stopOpacity={.01} />
        </linearGradient>)}</defs>
        {!spark && <CartesianGrid stroke="#263339" strokeDasharray="3 5" vertical={false} />}
        <XAxis dataKey="ts" type="number" domain={['dataMin', 'dataMax']} hide={spark}
          tickFormatter={labelTime} tick={{ fill: '#82959a', fontSize: 11 }} axisLine={false} tickLine={false}
          minTickGap={28} tickMargin={10} />
        <YAxis hide={spark} tickFormatter={format} width={78} tick={{ fill: '#82959a', fontSize: 11 }}
          axisLine={false} tickLine={false} tickCount={4} />
        {!spark && <Tooltip contentStyle={{ background: '#151f22', borderColor: '#314349', borderRadius: 7 }}
          labelFormatter={value => date(Number(value))} formatter={value => format(Number(value))} />}
        {lines.map(line => <Area key={line.key} type="monotone" dataKey={line.key} name={line.label}
          stroke={line.color} strokeWidth={spark ? 1.5 : 2} fill={`url(#${name}-${line.key})`}
          dot={false} isAnimationActive={false} />)}
      </AreaChart>
    </ResponsiveContainer>
  </div>;
}

function MetricCard({ title, icon, value, detail, color, points, metric }: {
  title: string; icon: ReactNode; value: string; detail: string; color: string; points: Point[]; metric: string;
}) {
  return <article className="metric panel">
    <div className="metric-label"><span style={{ color }}>{icon}</span>{title}</div>
    <div className="metric-value">{value}</div><div className="metric-detail" title={detail}>{detail}</div>
    <Chart data={points.filter(point => point[metric] != null)} lines={[{ key: metric, label: title, color }]}
      name={`spark-${metric}`} spark />
  </article>;
}

function Table({ columns, children }: { columns: string[]; children: ReactNode }) {
  return <div className="table-scroll"><table><thead><tr>
    {columns.map(column => <th scope="col" key={column}>{column}</th>)}
  </tr></thead><tbody>{children}</tbody></table></div>;
}

function ServicesTable({ services, open, compact = false }: {
  services: Service[]; open: (id: string) => void; compact?: boolean;
}) {
  if (!services.length) return <Empty>No services match this view.</Empty>;
  return <Table columns={compact ? ['Service', 'Status', 'CPU', 'Memory', 'Ports'] :
    ['Service', 'Status', 'CPU', 'Memory', 'Uptime', 'Ports', 'URLs']}>
    {services.map(service => <tr key={service.id}>
      <td><button className="table-link" onClick={() => open(service.id)}>
        <span className="row-icon">{service.kind === 'docker' ? <Box size={15} /> : <Server size={15} />}</span>
        <span>{service.name}<small>{service.kind}{service.group ? ` · ${service.group}` : ''}</small></span>
      </button></td>
      <td><Badge text={service.status} tone={isActive(service.status) ? 'good' : service.status === 'failed' ? 'danger' : 'neutral'} /></td>
      <td className="mono">{percent(service.cpu)}</td><td className="mono">{bytes(service.memory)}</td>
      {!compact && <td>{duration(service.uptime)}</td>}
      <td className="mono">{service.ports.length ? [...new Set(service.ports.map(port => port.port))].join(', ') : '—'}</td>
      {!compact && <td>{service.urls.length ? service.urls.map(url =>
        <a className="inline-link" key={url} href={url} target="_blank" rel="noreferrer">{new URL(url).host}</a>
      ) : '—'}</td>}
    </tr>)}
  </Table>;
}

function PortsTable({ sockets, services, compact = false }: { sockets: Socket[]; services: Service[]; compact?: boolean }) {
  const names = new Map(services.map(service => [service.id, service.name]));
  if (!sockets.length) return <Empty>No sockets in this view.</Empty>;
  return <Table columns={compact ? ['Bind address', 'Protocol', 'Scope'] :
    ['Bind address', 'Protocol', 'State', 'Peer', 'Process / service', 'Scope', 'Reachability']}>
    {sockets.map((socket, i) => <tr key={`${socket.key}-${i}`}>
      <td className="mono">{bind(socket.address, socket.port)}{socket.new && <span className="new-tag">NEW</span>}</td>
      <td className="mono muted protocol">{socket.protocol}</td>
      {!compact && <>
        <td>{socket.state}</td><td className="mono">{socket.remote ?? '—'}</td>
        <td>{(socket.service && (names.get(socket.service) ?? socket.service)) || socket.process || 'N/A'}
          {socket.process && socket.service && <small>{socket.process}{socket.pid ? ` · PID ${socket.pid}` : ''}</small>}
          {socket.source !== 'Socket' && <small>{socket.source}</small>}</td>
      </>}
      <td>{socket.scope}</td>
      {!compact && <td><Badge text={socket.reachability} tone={socket.reachability.includes('public') ? 'danger' :
        socket.reachability.includes('Potential') ? 'warn' : socket.reachability.startsWith('Confirmed') ? 'good' : 'neutral'} /></td>}
    </tr>)}
  </Table>;
}

function SitesTable({ sites, compact = false, select }: { sites?: Site[]; compact?: boolean; select: (id: string) => void }) {
  if (!sites?.length) return <Empty>{sites ? 'Configure an access log or local probe to observe a site.' : 'Loading traffic observations.'}</Empty>;
  return <Table columns={compact ? ['Site', 'Local probe', 'Requests', 'Est. visitors'] :
    ['Site', 'Local probe', 'Requests', 'Est. visitors', '2xx', '3xx', '4xx', '5xx', 'Mean response', 'Body bytes']}>
    {sites.map(site => <tr key={site.id}>
      <td><button className="table-link" onClick={() => select(site.id)}>
        <span>{site.name}<small>{[site.domain, site.log_status && `Log ${site.log_status.toLowerCase()}`].filter(Boolean).join(' · ')}</small></span>
      </button></td>
      <td><Badge text={site.code ? `${site.status} · ${site.code}` : site.status ?? 'N/A'}
        tone={site.status === 'Reachable' ? 'good' : ['HTTP error', 'Unreachable'].includes(site.status ?? '') ? 'warn' : 'neutral'} /></td>
      <td className="mono">{number(site.requests)}</td><td className="mono">{number(site.visitors)}</td>
      {!compact && <>
        {(['2xx', '3xx', '4xx', '5xx'] as const).map(code => <td className="mono" key={code}>{number(site[code])}</td>)}
        <td>{site.latency_ms == null ? 'N/A' : `${number(site.latency_ms, 1)} ms`}</td><td>{bytes(site.bytes)}</td>
      </>}
    </tr>)}
  </Table>;
}

function AlertList({ alerts }: { alerts: Alert[] }) {
  if (!alerts.length) return <Empty>No alerts in this view.</Empty>;
  return <ul className="alert-list">{alerts.map(alert =>
    <li key={alert.key}><Badge text={alert.active ? alert.level : 'Resolved'} tone={alert.active ?
      alert.level === 'Critical' ? 'danger' : 'warn' : 'neutral'} />
      <span>{alert.message}</span><time dateTime={new Date(alert.last * 1000).toISOString()}>{date(alert.last)}</time></li>
  )}</ul>;
}

function NetworkChart({ snapshot, data, period, set }: {
  snapshot?: Snapshot; data: Point[]; period: Period; set: (period: Period) => void;
}) {
  return <Panel title="Network throughput" icon={<Activity size={17} />} action={<PeriodPicker value={period} set={set} />}>
    <div className="chart-legend">
      <div><ArrowDown size={16} color={aqua} /><span>Download</span><strong>{bytes(snapshot?.network?.rx, true)}</strong></div>
      <div><ArrowUp size={16} color={violet} /><span>Upload</span><strong>{bytes(snapshot?.network?.tx, true)}</strong></div>
    </div>
    <Chart data={data} period={period} name="network-throughput" format={value => bytes(value, true)}
      lines={[{ key: 'rx', label: 'Download', color: aqua }, { key: 'tx', label: 'Upload', color: violet }]} />
  </Panel>;
}

function ServicesView({ list, selected, open }: { list: Service[]; selected: string; open: (id: string) => void }) {
  const [query, setQuery] = useState('');
  const [kind, setKind] = useState('all');
  const [status, setStatus] = useState('all');
  const [sort, setSort] = useState('cpu');
  const [period, setPeriod] = useState<Period>('1h');
  const service = list.find(row => row.id === selected);
  const history = usePoll<Metric[]>(service ? `/api/history?scope=${encodeURIComponent(service.id)}&period=${period}` : null, 12000);
  const series = points(history?.data ?? empty);
  const filtered = list.filter(item =>
    (!query || `${item.name} ${item.id} ${item.group ?? ''} ${item.urls.join(' ')} ${item.ports.map(port => port.port).join(' ')}`.toLowerCase().includes(query.toLowerCase())) &&
    (kind === 'all' || item.kind === kind) &&
    (status === 'all' || (status === 'active' ? isActive(item.status) : !isActive(item.status)))
  ).sort((a, b) => sort === 'name' ? a.name.localeCompare(b.name) :
    sort === 'cpu' ? (b.cpu ?? -1) - (a.cpu ?? -1) : (b.memory ?? -1) - (a.memory ?? -1));
  if (selected && !service) return <Panel title="Service"><Empty>This service is no longer in the inventory.</Empty>
    <button className="text-button inset" onClick={() => open('')}>All services</button></Panel>;
  if (service) return <div className="stack">
    <button className="text-button back" onClick={() => open('')}>‹ All services</button>
    <Panel title={service.name} action={<Badge text={service.status} tone={isActive(service.status) ? 'good' : 'warn'} />}>
      <div className="facts-grid">
        <Fact label="Type" value={service.kind} /><Fact label="CPU" value={percent(service.cpu)} />
        <Fact label="Memory" value={bytes(service.memory)} /><Fact label="Uptime" value={duration(service.uptime)} />
        <Fact label="Download" value={bytes(service.rx, true)} /><Fact label="Upload" value={bytes(service.tx, true)} />
      </div>
      {!!service.urls.length && <div className="site-links">{service.urls.map(url => <a href={url} key={url} target="_blank" rel="noreferrer">{url}</a>)}</div>}
    </Panel>
    <div className="two">
      <Panel title="CPU history" action={<PeriodPicker value={period} set={setPeriod} />}>
        <Chart name="service-cpu-history" data={series.filter(p => p.cpu != null)} period={period} format={percent}
          lines={[{ key: 'cpu', label: 'CPU', color: aqua }]} />
      </Panel>
      <Panel title="Memory history"><Chart name="service-memory-history" data={series.filter(p => p.memory != null)}
        period={period} format={bytes} lines={[{ key: 'memory', label: 'Memory', color: violet }]} /></Panel>
    </div>
    {series.some(p => p.rx != null || p.tx != null) && <Panel title="Network history">
      <Chart name="service-network-history" data={series.filter(p => p.rx != null || p.tx != null)} period={period}
        format={value => bytes(value, true)} lines={[{ key: 'rx', label: 'Download', color: aqua }, { key: 'tx', label: 'Upload', color: violet }]} /></Panel>}
    <Panel title="Processes">{service.processes.length ? <Table columns={['PID', 'Process', 'RSS']}>
      {service.processes.map(process => <tr key={process.pid}><td className="mono">{process.pid}</td><td>{process.name}</td><td>{bytes(process.rss)}</td></tr>)}
    </Table> : <Empty>No process membership available.</Empty>}</Panel>
    <Panel title="Listening ports"><PortsTable sockets={service.ports} services={list} /></Panel>
  </div>;
  return <Panel title="Service inventory" icon={<Box size={17} />} action={<span className="muted mono">{filtered.length} shown</span>}>
    <div className="filters">
      <label className="search"><Search size={16} /><input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search services…" aria-label="Search services" /></label>
      <select aria-label="Service type" value={kind} onChange={e => setKind(e.target.value)}>
        <option value="all">All types</option><option value="systemd">systemd</option><option value="docker">Docker</option><option value="process">Processes</option>
      </select>
      <select aria-label="Service status" value={status} onChange={e => setStatus(e.target.value)}>
        <option value="all">All statuses</option><option value="active">Active</option><option value="other">Other statuses</option>
      </select>
      <select aria-label="Sort services" value={sort} onChange={e => setSort(e.target.value)}>
        <option value="cpu">CPU usage</option><option value="memory">Memory usage</option><option value="name">Service name</option>
      </select>
    </div>
    <ServicesTable services={filtered} open={open} />
  </Panel>;
}

function Fact({ label, value }: { label: string; value: ReactNode }) {
  return <div className="fact"><span>{label}</span><strong>{value}</strong></div>;
}

function SecurityView({ security }: { security?: Snapshot['security'] }) {
  const ssh = security?.ssh_source && security.ssh_source !== 'Unavailable';
  return <div className="stack">
    <Panel title="Security signals" icon={<ShieldCheck size={17} />}>
      <div className="facts-grid">
        <Fact label="SSH failures · 24h" value={ssh ? number(security.ssh_24h.failed ?? 0) : 'N/A'} />
        <Fact label="SSH logins · 24h" value={ssh ? number(security.ssh_24h.accepted ?? 0) : 'N/A'} />
        <Fact label="SSH source" value={security?.ssh_source ?? 'N/A'} />
        <Fact label="Firewall" value={security?.firewall ?? 'N/A'} />
        <Fact label="Known blocked IPs" value={number(security?.blocked_ips?.length)} />
      </div>
      {!!security?.blocked_ips?.length && <p className="inset mono">{security.blocked_ips.join(' · ')}</p>}
    </Panel>
    <Panel title="Active alerts"><AlertList alerts={security?.alerts.filter(alert => alert.active) ?? []} /></Panel>
    <Panel title="Resolved alerts"><AlertList alerts={security?.alerts.filter(alert => !alert.active) ?? []} /></Panel>
  </div>;
}

function NetworkView({ snapshot, data, period, set }: {
  snapshot?: Snapshot; data: Point[]; period: Period; set: (value: Period) => void;
}) {
  const [ports, setPorts] = useState(true);
  const [query, setQuery] = useState('');
  const network = snapshot?.network;
  return <div className="stack">
    <NetworkChart snapshot={snapshot} data={data} period={period} set={set} />
    <Panel title="Interfaces" icon={<Network size={17} />}>
      <div className="facts-grid"><Fact label="Received" value={bytes(network?.received)} /><Fact label="Sent" value={bytes(network?.sent)} /></div>
      {network?.interfaces.length ? <Table columns={['Interface', 'IP addresses', 'Status', 'Received', 'Sent', 'Download', 'Upload']}>
        {network.interfaces.map(item => <tr key={item.name}>
          <td>{item.name}{item.selected && <small>Included in totals</small>}</td><td className="mono">{item.addresses.join(', ') || '—'}</td>
          <td><Badge text={item.up == null ? 'Unknown' : item.up ? 'Up' : 'Down'} tone={item.up ? 'good' : 'neutral'} /></td>
          <td>{bytes(item.received)}</td><td>{bytes(item.sent)}</td><td>{bytes(item.rx, true)}</td><td>{bytes(item.tx, true)}</td>
        </tr>)}
      </Table> : <Empty>No interfaces available.</Empty>}
    </Panel>
    <Panel title={ports ? 'Listening ports' : 'Active connections'} icon={<RadioTower size={17} />} action={<div className="periods">
      <button aria-pressed={ports} className={ports ? 'selected' : ''} onClick={() => setPorts(true)}>Listening</button>
      <button aria-pressed={!ports} className={!ports ? 'selected' : ''} onClick={() => setPorts(false)}>Connections</button>
    </div>}>
      <div className="filters"><label className="search"><Search size={16} /><input value={query} onChange={e => setQuery(e.target.value)} placeholder="Search sockets…" aria-label="Search sockets" /></label></div>
      <PortsTable services={snapshot?.services ?? []} sockets={(snapshot?.ports ?? []).filter(port =>
        port.listening === ports && `${port.address} ${port.port} ${port.remote ?? ''} ${port.protocol} ${port.process ?? ''} ${port.service ?? ''}`
          .toLowerCase().includes(query.toLowerCase()))} />
    </Panel>
    <Panel title="Firewall & reverse proxy">
      <div className="facts-grid"><Fact label="Firewall" value={snapshot?.security?.firewall ?? 'N/A'} />
        <Fact label="Known proxy routes" value={snapshot?.security?.proxy?.join(', ') || 'N/A'} /></div>
      <p className="inset muted">Exposure labels describe local binds and any reachability observations supplied by the administrator.</p>
    </Panel>
  </div>;
}

function readRoute(): { section: Section; item: string } {
  const [section, id = ''] = location.hash.slice(1).split('/', 2);
  try {
    return { section: tabs.find(tab => tab.id === section)?.id ?? 'overview', item: decodeURIComponent(id) };
  } catch {
    return { section: 'overview', item: '' };
  }
}
function navigate(section: Section, item = '') {
  location.hash = item ? `${section}/${encodeURIComponent(item)}` : section;
}

function App() {
  const [route, setRoute] = useState(readRoute);
  const [period, setPeriod] = useState<Period>('1h');
  const [webPeriod, setWebPeriod] = useState<Period>('24h');
  const [cores, setCores] = useState(false);
  useEffect(() => {
    const update = () => { setRoute(readRoute()); window.scrollTo({ top: 0 }); };
    window.addEventListener('hashchange', update);
    return () => window.removeEventListener('hashchange', update);
  }, []);
  const section = route.section;
  const current = usePoll<Snapshot>(section === 'overview' ? '/api/snapshot?summary=true' : '/api/snapshot', 3000);
  const snapshot = current?.data;
  const network = usePoll<Metric[]>(section === 'overview' || section === 'network' ? `/api/history?scope=network&period=${period}` : null, 9000);
  const host = usePoll<Metric[]>(section === 'overview' ? '/api/history' : null, 9000);
  const web = usePoll<Site[]>(section === 'web' || section === 'overview' ? `/api/web?period=${section === 'overview' ? '24h' : webPeriod}` : null, 15000);
  const netSeries = useMemo(() => points(network?.data ?? empty), [network?.data]);
  const hostSeries = useMemo(() => points(host?.data ?? empty), [host?.data]);
  const system = snapshot?.system;
  const disk = system?.disks[0];
  const critical = snapshot?.security?.alerts.some(alert => alert.active && alert.level === 'Critical');
  const degraded = snapshot && Object.values(snapshot.health).some(health => !health.ok);
  const alerts = snapshot?.counts.alerts;
  const health = current?.error ? 'Disconnected' : !system ? 'Collecting' : critical ? 'Critical' :
    degraded ? 'Collector issue' : alerts ? 'Attention needed' : 'Operational';
  const tone = critical || current?.error ? 'danger' : alerts || degraded ? 'warn' : system ? 'good' : 'neutral';
  const activeSite = web?.data?.find(site => site.id === route.item) ?? web?.data?.[0];
  return <div className="shell">
    <aside className="sidebar">
      <a href="#overview" className="brand" aria-label="AlpaCam overview"><span className="brand-icon" aria-hidden="true"><i /></span>
        <span><b>AlpaCam</b><small>CHUCKYLAB</small></span>
      </a>
      <nav aria-label="Dashboard">
        {tabs.map(({ id, title, Icon }) => <a key={id} href={`#${id}`} aria-current={section === id ? 'page' : undefined}>
          <Icon size={18} strokeWidth={1.8} /><span>{title}</span>{section === id && <ChevronRight size={15} className="nav-chevron" />}
        </a>)}
      </nav>
      <div className="sidebar-bottom"><div><span className="led" /> LOCAL OBSERVATION</div>
        <p>Every worldline needs an observer.</p><small>INFRASTRUCTURE GADGET #001</small></div>
    </aside>
    <div className="workspace">
      <header className="topbar"><div><Server size={16} /><span>{system?.hostname ?? 'AlpaCam'}</span></div>
        <div className="top-status"><span className="last-sample">{snapshot ? `Updated ${clock(snapshot.now)}` : 'Waiting for samples'}</span>
          <Badge text={health} tone={tone} /></div></header>
      <main>
        <div className="page-heading">
          <div><div className="eyebrow">CHUCKYLAB OBSERVATION SYSTEM</div>
            <h1>{section === 'overview' ? 'Server overview' : tabs.find(tab => tab.id === section)?.title}</h1>
            {section === 'overview' && <p>{system?.os ?? 'Linux host'} <span>·</span> Uptime {duration(system?.uptime)}</p>}</div>
          {section === 'overview' && <button className="outline-button" onClick={() => setCores(!cores)} aria-expanded={cores}><Cpu size={16} /> {cores ? 'Hide CPU details' : 'CPU details'}</button>}
        </div>
        {current?.error && <p className="banner" role="status">Live updates are unavailable. Showing the latest received observations.</p>}
        {section === 'overview' && <>
          <div className="metrics">
            <MetricCard title="CPU usage" value={percent(system?.cpu)} detail={system?.cpu_model ?? 'CPU model unavailable'}
              icon={<Cpu size={17} />} color={aqua} points={hostSeries} metric="cpu" />
            <MetricCard title="Memory" value={percent(system?.ram.percent)} detail={`${bytes(system?.ram.used)} used · ${bytes(system?.ram.available)} available / ${bytes(system?.ram.total)}`}
              icon={<MemoryStick size={17} />} color={violet} points={hostSeries} metric="ram" />
            <MetricCard title="Storage" value={percent(disk?.percent)} detail={`${bytes(disk?.used)} used · ${bytes(disk?.free)} free`}
              icon={<HardDrive size={17} />} color="#79aadf" points={hostSeries} metric="disk" />
            <MetricCard title="CPU temperature" value={system?.temperature == null ? 'N/A' : `${number(system.temperature, 1)} °C`}
              detail={`${number(system?.sensors.length)} sensors detected`} icon={<Thermometer size={17} />} color={amber}
              points={hostSeries} metric="temperature" />
          </div>
          {cores && <div className="two">
            <Panel title="Logical CPU load" icon={<Cpu size={17} />}>
              <div className="facts-grid"><Fact label="Physical cores" value={number(system?.physical_cores)} />
                <Fact label="Logical cores" value={number(system?.logical_cores)} /></div>
              {system?.cores.length ? <div className="cores">{system.cores.map((load, i) => <div key={i}>
                <span>CPU {i}</span><progress max={100} value={load ?? undefined} aria-label={`CPU ${i}`} /><b>{percent(load)}</b>
              </div>)}</div> : <Empty>Per-core samples are unavailable.</Empty>}
            </Panel>
            <Panel title="Thermal sensors" icon={<Thermometer size={17} />}>{system?.sensors.length ?
              <Table columns={['Sensor', 'Current', 'High', 'Critical']}>{system.sensors.map((sensor, i) => <tr key={i}>
                <td>{sensor.label}<small>{sensor.driver}</small></td>{[sensor.current, sensor.high, sensor.critical].map((value, index) =>
                  <td key={index}>{value == null ? 'N/A' : `${number(value, 1)} °C`}</td>)}
              </tr>)}</Table> : <Empty>No readable thermal sensors.</Empty>}</Panel>
          </div>}
          <div className="overview-middle">
            <NetworkChart snapshot={snapshot} data={netSeries} period={period} set={setPeriod} />
            <Panel title="Host inventory" icon={<Gauge size={17} />} className="inventory">
              {([
                ['Active services', snapshot?.counts.services, 'services', Box],
                ['Listening ports', snapshot?.counts.listeners, 'network', RadioTower],
                ['Active alerts', snapshot?.counts.alerts, 'security', ShieldCheck],
              ] as const).map(([label, value, id, Icon]) => <a href={`#${id}`} key={id}>
                <span className="row-icon"><Icon size={17} /></span><span>{label}</span><strong className={id === 'security' && value ? 'alert-number' : ''}>{number(value)}</strong><ChevronRight size={15} />
              </a>)}
              <div className="inventory-foot"><Wifi size={15} /> Samples collected locally</div>
            </Panel>
          </div>
          <div className="two overview-tables">
            <Panel title="Active services" icon={<Box size={17} />} action={<a className="text-button" href="#services">All services <ChevronRight size={15} /></a>}>
              <ServicesTable services={(snapshot?.services ?? []).filter(item => isActive(item.status))} open={id => navigate('services', id)} compact />
            </Panel>
            <Panel title="Web traffic" icon={<ChartNoAxesCombined size={17} />} action={<a className="text-button" href="#web">Last 24h <ChevronRight size={15} /></a>}>
              <SitesTable sites={web?.data} select={id => navigate('web', id)} compact />
            </Panel>
            <Panel title="Listening ports" icon={<RadioTower size={17} />} action={<a className="text-button" href="#network">All ports <ChevronRight size={15} /></a>}>
              <PortsTable sockets={snapshot?.ports ?? []} services={snapshot?.services ?? []} compact />
            </Panel>
            <Panel title="Security alerts" icon={<ShieldCheck size={17} />} action={<a className="text-button" href="#security">Security <ChevronRight size={15} /></a>}>
              <AlertList alerts={snapshot?.security?.alerts.filter(alert => alert.active).slice(0, 5) ?? []} />
            </Panel>
          </div>
        </>}
        {section === 'services' && <ServicesView list={snapshot?.services ?? []} selected={route.item} open={id => navigate('services', id)} />}
        {section === 'network' && <NetworkView snapshot={snapshot} data={netSeries} period={period} set={setPeriod} />}
        {section === 'web' && <div className="stack">
          <Panel title="Sites" icon={<ChartNoAxesCombined size={17} />} action={<PeriodPicker value={webPeriod} set={setWebPeriod} />}>
            <SitesTable sites={web?.data} select={id => navigate('web', id)} />
            <p className="inset muted">Visitors are estimated from distinct logged client addresses. Requests and active users measure different things.</p>
          </Panel>
          {activeSite && <Panel title={`Requests · ${activeSite.name}`} action={
            <select aria-label="Traffic chart site" value={activeSite.id} onChange={e => navigate('web', e.target.value)}>
              {web?.data?.map(site => <option key={site.id} value={site.id}>{site.name}</option>)}
            </select>
          }><Chart data={activeSite.history ?? []} name="web-requests" period={webPeriod}
            lines={[{ key: 'requests', label: 'Requests', color: aqua }]} /></Panel>}
        </div>}
        {section === 'security' && <SecurityView security={snapshot?.security} />}
      </main>
    </div>
  </div>;
}

createRoot(document.getElementById('root')!).render(<StrictMode><App /></StrictMode>);
