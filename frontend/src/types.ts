export type Alarm = {
  id: number;
  site: string;
  site_name?: string;
  mac: string;
  point: string;
  kind: "threshold_high" | "threshold_low" | "comm_loss";
  started_at: string;
  cleared_at?: string | null;
  trigger_value: number | null;
  threshold: number | null;
  clear_reason?: string | null;
};

export type Fault = {
  id: string;
  type: "overheat" | "spike" | "stuck" | "comm_loss";
  source: "auto" | "manual";
  site: string;
  site_name: string;
  mac: string;
  started_at: number;
  ends_at: number;
};

export type FaultProgress = {
  silent_s: number | null;
  comm_loss_seconds: number;
  temp: { value: number; quality: string; ts: string } | null;
  high: number | null;
  alarm_at: string | null;
};

/** 品質規則卡片點開後的一筆：suspect 讀值或拒收紀錄 */
export type QualitySample = {
  site: string; site_name: string; mac: string | null; point: string | null;
  // suspect
  ts?: string; value?: number; quality_reason?: string; source_raw?: string | null;
  // rejected
  received_at?: string; reason?: string; detail?: string | null; payload?: string;
};

export type RawItem = { site: string; partition: number; offset: number; received_at: number; payload: string };

export type GroupState = {
  state: string;
  members: { client_id: string; partitions: number[] }[];
  partitions: { partition: number; owner: string | null; end_offset: number; committed: number; lag: number | null }[];
};

export type Snapshot = {
  ready: boolean;
  generated_at: number;
  served_by: string;
  platform: {
    first_reading_at: string | null;
    readings_total: number;
    suspect_total: number;
    rejected_total: number;
    alarms_total: number;
    sites: number;
    devices: number;
  };
  pg_started_at: number;
  alarms_active: Alarm[];
  alarms_24h: Alarm[];
  alarms_24h_total?: number;
  flow: {
    rates: Record<string, Record<string, number>>;
    up: Record<string, number>;
    started: Record<string, number>;
    mosquitto: { uptime_s: number | null; clients: string | null; msgs_per_min: string | null };
  };
  kafka: { ok: boolean; topic?: string; groups?: Record<string, GroupState>; error?: string };
  simulator: {
    devices_total?: number;
    devices_running?: number;
    active_faults?: Fault[];
    next_auto_fault_at?: number;
  };
  faults: { available_at: number; types: string[]; duration_s: number };
  fault_progress?: Record<string, FaultProgress>;
  raw_recent: RawItem[];
  partition_map?: { partition: number; sites: { site: string; name: string; macs: string[] }[] }[];
  quality_1h?: {
    written: Record<string, number>;
    suspect: Record<string, number>;
    rejected: Record<string, number>;
  };
  shadow?: { description: string; compared_1h: number; diffs_1h: Record<string, number> };
  shadow_samples?: {
    ts: string; site: string; mac: string; point: string; value: number;
    prod_quality: string; candidate_quality: string; candidate_reason: string | null;
  }[];
  throughput_1h?: [number, number][];
};

export type SiteSummary = { site: string; name: string; template: string; devices: number; active_alarms: number };

export type SiteDetail = {
  site: string;
  name: string;
  template: string;
  yaml: string;
  config: {
    device_id_field: string;
    comm_loss_seconds: number;
    alarm_thresholds: { point: string; high: number | null; low: number | null; deadband: number;
      only_when_running: boolean; startup_grace_minutes: number }[];
  };
  points: Record<string, { label: string; unit: string; source: string; source_unit: string }>;
};

export type PointReading = {
  ts: string; value: number; quality: "good" | "suspect"; quality_reason: string | null; source_raw: string;
};

export type SiteLive = {
  generated_at: number;
  served_by: string;
  devices: { mac: string; last_seen: string | null; points: Record<string, PointReading> }[];
  raw: RawItem[];
  alarms: Alarm[];
  faults: Fault[];
};

export type Series = { minutes: number; series: Record<string, Record<string, [number, number, string][]>> };
