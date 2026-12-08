export type Health = 'HEALTHY' | 'WARNING' | 'CRITICAL' | 'UNKNOWN';
export type Severity = 'INFO' | 'WARNING' | 'CRITICAL';

export interface Kpi {
  name: string;
  value: number | string | null;
  unit: string;
  status: Health;
  description: string;
  trend: { ts: string; v: number }[];
}

export interface Overview {
  health: { status: Health; reasons: string[] };
  last_updated: string | null;
  sampler_error: string | null;
  kpis: Kpi[];
  database: string;
  environment: string;
  probe_latency_ms: number | null;
  recent_alerts: { id: number; severity: Severity; title: string; created_at: string; acknowledged: boolean }[];
  agent: AgentSummary;
}

export interface AgentSummary {
  process_alive: boolean | null;
  enabled: boolean | null;
  state: string;
  heartbeat_age_s?: number | null;
}

export interface HistoryPoint {
  ts: string;
  db_up: boolean;
  total_connections: number | null;
  active_connections: number | null;
  idle_connections: number | null;
  idle_in_tx: number | null;
  waiting_sessions: number | null;
  max_connections: number | null;
  tps: number | null;
  commits_per_sec: number | null;
  rollbacks_per_sec: number | null;
  error_rate_pct: number | null;
  cache_hit_ratio: number | null;
  avg_query_ms: number | null;
  slow_queries: number | null;
  longest_query_s: number | null;
  lock_waits: number | null;
  connection_utilization: number | null;
}

export interface SimulationLive {
  elapsed_s: number;
  active_workers: number;
  ops_total: number;
  success: number;
  failed: number;
  ops_per_sec: number;
  avg_latency_ms: number | null;
  p95_latency_ms: number | null;
  errors: Record<string, number>;
  last_errors: string[];
  peak_db_connections: number;
  probe_latency_ms: number | null;
  remaining_s: number;
  result: Record<string, unknown>;
}

export interface SimulationRun {
  id: number;
  scenario: 'concurrent_spike' | 'heavy_query' | 'connection_pressure';
  label: string;
  status: string;
  config: Record<string, unknown>;
  started_at: string;
  finished_at: string | null;
  total_ops: number;
  success_ops: number;
  failed_ops: number;
  avg_latency_ms: number | null;
  p50_latency_ms: number | null;
  p95_latency_ms: number | null;
  p99_latency_ms: number | null;
  max_latency_ms: number | null;
  throughput_ops: number | null;
  peak_db_connections: number | null;
  errors: Record<string, number>;
  result: Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
  error_message: string | null;
  live: SimulationLive | null;
}

export interface SimMetric {
  ts: string;
  elapsed_s: number;
  active_workers: number;
  ops_total: number;
  errors_total: number;
  ops_per_sec: number;
  avg_latency_ms: number | null;
  p95_latency_ms: number | null;
  db_connections: number | null;
  db_waiting: number | null;
  probe_latency_ms: number | null;
}

export interface TemplateParam {
  name: string;
  kind: 'int' | 'str' | 'choice';
  default: number | string;
  min: number | null;
  max: number | null;
  choices: string[];
  label: string;
}

export interface QueryTemplate {
  id: string;
  name: string;
  pattern: string;
  description: string;
  sql: string;
  heavy: boolean;
  params: TemplateParam[];
}

export interface PlanNode {
  depth: number;
  node_type: string;
  relation: string | null;
  index_name: string | null;
  join_type: string | null;
  total_cost: number | null;
  plan_rows: number | null;
  actual_rows: number | null;
  actual_total_time: number | null;
  loops: number | null;
  filter: string | null;
  rows_removed_by_filter: number | null;
  sort_method: string | null;
  sort_space_type: string | null;
}

export interface Recommendation {
  severity: 'high' | 'medium' | 'low' | 'info';
  title: string;
  detail: string;
}

export interface Analysis {
  id: number;
  created_at: string;
  template_id: string;
  params: Record<string, unknown>;
  analyzed: boolean;
  context: string;
  execution_ms: number | null;
  planning_ms: number | null;
  total_cost: number | null;
  rows_returned: number | null;
  recommendations: Recommendation[];
  error_message: string | null;
  summary: {
    node_types?: string[];
    nodes?: PlanNode[];
    indexes_used?: string[];
    uses_index?: boolean;
    max_row_misestimate?: number | null;
  };
  plan?: Record<string, unknown>;
}

export interface OptimizationCase {
  id: string;
  title: string;
  template_id: string;
  index_name: string;
  index_ddl: string;
  explanation: string;
  index_present: boolean;
}

export interface Comparison {
  id: number;
  created_at: string;
  case_id: string;
  params: Record<string, unknown>;
  before_ms: number;
  after_ms: number;
  before_samples: number[];
  after_samples: number[];
  improvement_pct: number | null;
  speedup: number | null;
  index_name: string;
  index_used_after: boolean | null;
  notes: string | null;
  before?: Analysis;
  after?: Analysis;
}

export interface PerfTest {
  id: number;
  profile: 'baseline' | 'load' | 'spike';
  label: string;
  status: string;
  config: Record<string, unknown>;
  started_at: string;
  finished_at: string | null;
  duration_s: number | null;
  max_vus: number | null;
  total_requests: number | null;
  successful_requests: number | null;
  failed_requests: number | null;
  avg_latency_ms: number | null;
  med_latency_ms: number | null;
  p90_latency_ms: number | null;
  p95_latency_ms: number | null;
  p99_latency_ms: number | null;
  max_latency_ms: number | null;
  requests_per_sec: number | null;
  error_rate: number | null;
  error_message: string | null;
  timeline: { t: number; rps: number; vus: number; errors: number; avg_ms: number | null; p95_ms: number | null }[] | null;
  log_tail: string | null;
  live: { elapsed_s: number; requests_so_far: number; timeline: PerfTest['timeline'] } | null;
}

export interface Alert {
  id: number;
  created_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  severity: Severity;
  database_name: string;
  metric_name: string;
  observed_value: number | null;
  threshold: number | null;
  unit: string;
  title: string;
  description: string;
  query_id: string | null;
  pid: number | null;
  recommended_action: string;
  occurrences: number;
  acknowledged: boolean;
  acknowledged_at: string | null;
  acknowledged_by: string | null;
  email_status: string;
  details: Record<string, unknown>;
}
