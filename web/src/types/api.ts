/**
 * Strict TypeScript DTOs aligned with all 20 backend endpoints in scripts/admin_api.py
 * and scripts/admin_maintenance.py.
 */

export interface AdminUser {
  name: string;
  admin: boolean;
  prod: boolean;
  code: boolean;
}

export type WriteOriginSource =
  | 'ELK_HTTP_ADMIN_ORIGIN'
  | 'ELK_DOMAIN'
  | 'loopback'
  | 'unconfigured';

export interface TokensStorageInfo {
  writable: boolean;
  path: string;
  reason: string;
}

export type AuthMode = 'session' | 'bearer';

/* GET /api/admin/auth/status */
export interface AuthStatusResponse {
  server_version: string;
  configured: boolean;
  setup_required?: boolean;
  session_ttl_sec: number;
  write_enabled?: boolean;
  write_hint?: string;
  config_storage?: TokensStorageInfo;
}

/* POST /api/admin/auth/setup */
export interface SetupRequest {
  setup_token: string;
  username: string;
  password: string;
}

/* POST /api/admin/auth/login */
export interface LoginRequest {
  username: string;
  password: string;
}

/* POST /api/admin/auth/logout */
export interface LogoutResponse {
  ok: boolean;
}

/* POST /api/admin/auth/password */
export interface ChangePasswordRequest {
  current_password: string;
  new_password: string;
}

export interface ChangePasswordResponse {
  ok: boolean;
  must_change_password: boolean;
}

/* 1. GET /api/admin/me */
export interface MeResponse {
  user: AdminUser;
  server_version: string;
  write_enabled: boolean;
  write_origin_source: WriteOriginSource;
  write_origins: string[];
  write_hint: string;
  tokens_storage: TokensStorageInfo;
  batch: number;
  auth_mode: AuthMode;
  must_change_password: boolean;
  session_ttl_sec: number;
  mcp_base_url: string;
  gitnexus_enabled: boolean;
}

/* Snapshot wrapper */
export type SnapshotStatus = 'unprobed' | 'fresh' | 'stale' | 'error';

export interface SnapshotEnvelope<T> {
  status: SnapshotStatus;
  collected_at: number | null;
  ttl_sec: number;
  refreshing: boolean;
  error: string | null;
  data: T | null;
}

export interface GcPolicy {
  branch_days: number;
  exact_days: number;
  lease_sec: number;
}

export interface WorktreeCounts {
  fresh: number;
  stale: number;
  building: number;
  failed: number;
  missing: number;
  residue: number;
  total: number;
}

export interface TopWorktreeSummary {
  name: string;
  size: number;
  state: WorktreeState;
  kind: WorktreeKind;
  idle_days: number;
  expired: boolean;
}

export interface OverviewStorageData {
  cache_path: string;
  disk_total_bytes: number;
  disk_used_bytes: number;
  disk_free_bytes: number;
  disk_used_pct: number;
  worktrees_bytes: number;
  worktrees_code_bytes: number;
  worktrees_index_bytes: number;
  repos_bytes: number;
  repo_count: number;
  worktree_counts: WorktreeCounts;
  gc_policy: GcPolicy;
  volumes?: Record<string, number>;
  expired_count?: number;
  reclaimable_bytes?: number;
  top_worktrees?: TopWorktreeSummary[];
  runtime_anomaly_count?: number;
}

export interface LogCoverage {
  requested_since: string;
  requested_until: string;
  earliest_ts: string | null;
  latest_ts: string | null;
  rotated_truncated: boolean;
  status: 'empty' | 'partial' | 'full';
  label: string;
  total_readable_records?: number;
}

export interface CallsSummary {
  total: number;
  ok: number;
  fail: number;
  fail_rate: number;
  avg_ms: number;
  p50_ms?: number;
  p95_ms: number;
  p99_ms?: number;
  active_users?: number;
  prod_calls?: number;
  healed_total: number;
}

export interface CallsByEnvItem {
  env: string;
  total: number;
  fail: number;
  avg_ms: number;
  production: boolean;
}

export interface LatencyBucketItem {
  key: 'lt_500' | '500_2s' | '2s_10s' | 'gt_10s' | string;
  label: string;
  count: number;
}

export interface CallsCategoryCount {
  cat: string;
  count: number;
}

export interface CallItem {
  id: string;
  ts: string;
  pid?: number;
  tool: string;
  env: string;
  args: string[];
  ok: boolean;
  ms: number;
  user?: string;
  cat?: string;
  err?: string;
  where?: string;
  healed?: Array<string | Record<string, unknown>>;
  ref_trace_id?: string;
  ref_host?: string;
  ref_repo?: string;
  ref_window?: {
    since: string;
    until: string;
  };
  window_estimated?: boolean;
}

export interface OverviewCalls24hData {
  coverage: LogCoverage;
  summary: CallsSummary;
  by_cat: CallsCategoryCount[];
  by_tool?: CallsByToolItem[];
  by_user?: CallsByUserItem[];
  by_env?: CallsByEnvItem[];
  latency_buckets?: LatencyBucketItem[];
  trend?: CallsTrendBucket[];
  slow_calls?: CallItem[];
  recent_incidents: CallItem[];
}

export interface ElkConnectivityItem {
  env: string;
  production: boolean;
  default: boolean;
  status: 'ok' | 'error' | 'protected_unprobed';
  ms?: number | null;
  detail: string;
}

export interface OverviewElkConnectivityData {
  default_env: string;
  total: number;
  non_prod_total: number;
  non_prod_ok: number;
  prod_count: number;
  items: ElkConnectivityItem[];
}

export interface OverviewMembersSummary {
  total: number;
  enabled: number;
  disabled: number;
  prod: number;
  code: number;
  admin: number;
}

export interface OverviewTasksSummary {
  running: number;
  queued: number;
  success_24h: number;
  failed_24h: number;
}

/* 2. GET /api/admin/overview */
export interface OverviewResponse {
  server: {
    name: string;
    version: string;
    pid: number;
    host: string;
    port: number;
    scheme: string;
    uptime_sec: number;
    started_at: number;
    code_mtime: number;
    code_stale: boolean;
    no_auth: boolean;
    disabled_tools: string[];
    max_body: number;
    admin_origin: string[];
    admin_origin_source: WriteOriginSource;
    write_enabled: boolean;
    write_hint: string;
  };
  gitnexus: {
    enabled: boolean;
    port: number | null;
    pid: number | null;
    restarts: number;
    started_at: number | null;
    error: string | null;
  };
  schedulers: {
    repo_sync: {
      enabled: boolean;
      interval_sec: number;
      running: boolean;
      last_finished: number | null;
      next_run: number | null;
      last_error: string | null;
      total_projects: number;
    };
    worktree_refresh: {
      enabled: boolean;
      interval_sec: number;
    };
    on_demand_clones: Record<string, unknown>;
    gc: GcPolicy;
  };
  snapshots: {
    storage: SnapshotEnvelope<OverviewStorageData>;
    calls_24h: SnapshotEnvelope<OverviewCalls24hData>;
    elk_connectivity: SnapshotEnvelope<OverviewElkConnectivityData>;
  };
  members_summary?: OverviewMembersSummary;
  tasks_summary?: OverviewTasksSummary;
}

/* 3. GET /api/admin/storage */
export type WorktreeKind = 'branch' | 'exact' | 'residue';
export type WorktreeState =
  | 'fresh'
  | 'stale'
  | 'building'
  | 'failed'
  | 'missing'
  | 'residue'
  | 'unknown';

export interface StorageWorktreeItem {
  name: string;
  version: string;
  kind: WorktreeKind;
  size: number;
  index_bytes: number;
  source_bytes: number;
  idle_days: number;
  limit_days: number;
  leased: boolean;
  state: WorktreeState;
  dirty: boolean | null;
  commit: string | null;
  protected: boolean;
  expired: boolean;
}

export interface StorageRepoItem {
  name: string;
  size: number;
  gitlab_path: string;
  kind: 'managed' | 'stale' | 'local';
  fetched: number | null;
}

export interface StoragePartition {
  total: number;
  used: number;
  free: number;
}

export interface StorageFullData extends OverviewStorageData {
  worktrees: StorageWorktreeItem[];
  repositories: StorageRepoItem[];
  partitions: Record<string, StoragePartition>;
  volumes: Record<string, number>;
  runtime: Record<string, string[]>;
  errors: string[];
}

export type StorageSnapshot = SnapshotEnvelope<StorageFullData>;

/* 4. DELETE /api/admin/storage/worktree */
export interface DeleteWorktreeRequest {
  name: string;
  version: string;
}

export interface DeleteWorktreeResponse {
  name: string;
  deleted: boolean;
  audit_warning: string | null;
}

/* 5. POST /api/admin/storage/gc */
export interface GcDryRunRequest {
  dry_run: true;
  days?: number;
  exact_days?: number;
}

export interface GcPreviewItem {
  name: string;
  bytes: number;
}

export interface GcDryRunResponse {
  preview_id: string;
  expires_in: number;
  days: number;
  exact_days: number;
  items: GcPreviewItem[];
}

export interface GcExecuteRequest {
  preview_id: string;
  names: string[];
  dry_run?: false;
}

export interface GcResult {
  deleted: string[];
  skipped: Array<{ name: string; reason: string }>;
  failed: Array<{ name: string; reason: string }>;
  warnings: Array<{ name: string; reason: string }>;
  bytes: number;
}

/* 6. POST /api/admin/storage/index */
export interface RebuildIndexRequest {
  name: string;
  version?: string;
  commit?: string;
}

/* 7. POST /api/admin/code/prepare */
export interface PrepareCodeRequest {
  env?: string;
  repo: string;
  branch?: string;
  commit?: string;
  index?: boolean;
  refresh?: boolean;
  confirm_production?: boolean;
}

/* 8. POST /api/admin/repos/clone */
export interface CloneRepoRequest {
  env?: string;
  git_url: string;
  access_token: string;
  branch?: string;
  commit?: string;
  index?: boolean;
  refresh?: boolean;
  confirm_production?: boolean;
}

/* 9. POST /api/admin/repos/sync */
export interface RepoSyncResult {
  started: number;
  total: number;
  updated: number;
  failed: Array<{ repo: string; error: string }>;
}

/* 10. POST /api/admin/doctor */
export interface DoctorRequest {
  connectivity?: boolean;
  fix?: boolean;
  confirm_production?: boolean;
  days?: 1 | 7 | 30;
}

export type DoctorRowLevel = 'SEC' | 'OK' | 'WARN' | 'FAIL' | 'FIXED';

export interface DoctorRow {
  level: DoctorRowLevel;
  message: string;
  action: string | null;
}

export interface DoctorResult {
  title: string;
  elapsed_ms: number;
  rows: DoctorRow[];
}

/* 11 & 12. GET /api/admin/tasks & /api/admin/tasks/:id */
export type TaskKind = 'gc' | 'repo_sync' | 'doctor' | 'index' | 'prepare' | 'clone';
export type TaskStatus = 'queued' | 'running' | 'success' | 'failed';

export interface TaskRetryPayload {
  mode: 'prepare';
  arguments: Record<string, unknown>;
}

export interface AdminTask {
  id: string;
  kind: TaskKind;
  target: Record<string, unknown> | unknown[] | string;
  actor: string;
  created: number;
  status: TaskStatus;
  result: unknown | null;
  error: string | null;
  audit_warning: string | null;
  log?: string;
  retry?: TaskRetryPayload;
}

export interface TasksListResponse {
  items: AdminTask[];
}

/* 13-16. Tokens / Members */
export type TokenSource = 'file' | 'env' | 'legacy';

export interface TokenMember {
  name: string;
  prod: boolean;
  admin: boolean;
  code: boolean;
  disabled: boolean;
  source: TokenSource;
  fingerprint: string;
  sha256?: string;
  recoverable?: boolean;
  version: string;
  calls: number;
  last_seen: string | null;
}

export interface GitLabSourceItem {
  id: string;
  name: string;
  url: string;
  groups: string;
  state: string;
  finished: string | null;
}

export interface TokensListResponse {
  items: TokenMember[];
  coverage: LogCoverage;
}

export interface CreateTokenRequest {
  name: string;
  prod?: boolean;
  admin?: boolean;
  code?: boolean;
  disabled?: boolean;
}

export interface PatchTokenRequest {
  version: string;
  prod?: boolean;
  admin?: boolean;
  code?: boolean;
  disabled?: boolean;
  rotate?: boolean;
  snippet_only?: boolean;
}

export interface DeleteTokenRequest {
  version?: string;
}

export interface TokenSnippet {
  name: string;
  sha256: string;
  prod: boolean;
  admin: boolean;
  code: boolean;
  disabled: boolean;
}

export interface TokenMutationResponse {
  name: string;
  applied: boolean;
  token?: string;
  clients?: Record<string, string>;
  snippet?: TokenSnippet;
}

export interface DeleteTokenResponse {
  name: string;
  applied: boolean;
}

/* 17. GET /api/admin/logs/calls */
export interface CallsLogQuery {
  days?: number;
  hours?: number;
  since?: string;
  until?: string;
  user?: string;
  tool?: string;
  env?: string;
  cat?: string;
  ok?: boolean;
  event_id?: string;
  page?: number;
  page_size?: number;
}

export interface CallsByToolItem {
  tool: string;
  total: number;
  fail: number;
  avg_ms: number;
}

export interface CallsByUserItem {
  user: string;
  total: number;
  fail: number;
  prod_calls: number;
  last_ts: string | null;
}

export interface CallsTrendBucket {
  bucket: string;
  total: number;
  ok?: number;
  fail: number;
  avg_ms?: number;
}

export interface CallsLogResponse {
  coverage: LogCoverage;
  summary: CallsSummary;
  by_tool: CallsByToolItem[];
  by_cat: CallsCategoryCount[];
  by_user: CallsByUserItem[];
  by_env?: CallsByEnvItem[];
  latency_buckets?: LatencyBucketItem[];
  slow_calls: CallItem[];
  trend: CallsTrendBucket[];
  recent_incidents: CallItem[];
  filtered_total: number;
  page: number;
  page_size: number;
  items: CallItem[];
}

/* 18. GET /api/admin/logs/audit */
export interface AuditLogQuery {
  days?: number;
  actor?: string;
  action?: string;
  task_id?: string;
  page?: number;
  page_size?: number;
}

export interface AdminAuditItem {
  id: string;
  ts: string;
  actor: string;
  action: string;
  target: string;
  ok: boolean | null;
  phase?: 'accepted' | 'finished';
  operation_id?: string;
  detail?: string;
  diff?: {
    before?: unknown;
    after?: unknown;
  };
  task_id?: string;
}

export interface AuditLogResponse {
  coverage: LogCoverage;
  total: number;
  page: number;
  page_size: number;
  items: AdminAuditItem[];
}

/* 19. GET /api/admin/logs/files & /file */
export interface OpLogFileInfo {
  name: string;
  exists: boolean;
  size: number;
  mtime: number | null;
}

export interface OpLogFilesResponse {
  files: OpLogFileInfo[];
}

export interface OpLogFileResponse {
  file: string;
  exists: boolean;
  size: number;
  mtime: number | null;
  total_matched: number | null;
  truncated: boolean;
  lines: string[];
  error?: string;
}

/* 20. POST /api/admin/tool */
export type AdminToolName =
  | 'elk_envs'
  | 'elk_ping'
  | 'elk_indices'
  | 'elk_fields'
  | 'elk_search'
  | 'elk_trace'
  | 'elk_agg'
  | 'elk_query_dsl'
  | 'code_repos'
  | 'code_services'
  | 'code_locate';

export interface AdminToolRequest {
  name: AdminToolName;
  arguments: Record<string, unknown>;
}

export interface ElkEnvInfo {
  name: string;
  aliases: string[];
  production: boolean;
}

export type ElkEnvMode = 'es' | 'kibana';
export type ElkEnvAuthType = 'none' | 'basic' | 'apikey';
export type ElkSecretKind = 'inline' | 'env' | 'keychain' | 'missing' | 'none';

export interface ElkEnvConfigItem {
  name: string;
  url: string;
  mode: ElkEnvMode;
  index: string;
  tier: string;
  aliases: string[];
  production: boolean;
  disabled: boolean;
  is_default: boolean;
  auth_type: ElkEnvAuthType;
  username: string;
  has_secret: boolean;
  secret_kind: ElkSecretKind;
  secret_ref: string;
  branch: string;
  align: string;
  verify_ssl: boolean;
  ca_cert: string;
  kibana_space: string;
  kibana_api: string;
  proxy: string;
  timeout: number | null;
  max_size: number | null;
  mask: boolean | null;
  auto_index: boolean | null;
  columns: string[];
  follow_keys: string[];
  related: 'auto' | 'off' | Record<string, string>;
  indices: Record<string, string>;
  fields: Record<string, string>;
  service_map: Record<string, string>;
  editable: boolean;
}

export interface ElkEnvsConfigResponse {
  source: 'unified' | 'file' | 'env' | 'ccswitch';
  source_label: string;
  writable: boolean;
  path: string;
  reason: string;
  default_env: string;
  items: ElkEnvConfigItem[];
}

export interface ElkEnvSaveRequest {
  name?: string;
  url?: string;
  mode?: ElkEnvMode;
  index?: string;
  tier?: string;
  aliases?: string[];
  production?: boolean;
  disabled?: boolean;
  is_default?: boolean;
  auth_type?: ElkEnvAuthType;
  username?: string;
  password?: string;
  api_key?: string;
  clear_secret?: boolean;
  branch?: string;
  align?: string;
  verify_ssl?: boolean;
  ca_cert?: string;
  kibana_space?: string;
  kibana_api?: string;
  proxy?: string;
  timeout?: number | null;
  max_size?: number | null;
  mask?: boolean | null;
  auto_index?: boolean | null;
  columns?: string[];
  follow_keys?: string[];
  related?: 'auto' | 'off' | Record<string, string>;
  indices?: Record<string, string>;
  fields?: Record<string, string>;
  service_map?: Record<string, string>;
}

export interface ElkEnvMutationResponse {
  applied: boolean;
  item: ElkEnvConfigItem | null;
  default_env: string;
}

export interface ElkEnvDeleteResponse {
  name: string;
  deleted: boolean;
  default_env: string;
}

export interface ElkEnvTestResponse {
  ok: boolean;
  ms: number;
  detail: string;
}

export interface ElkEnvsToolResult {
  environments: ElkEnvInfo[];
  default: string;
  text: string;
}

export interface ElkLogRow {
  time: string;
  timestamp: string;
  level: string;
  trace: string;
  host: string;
  message: string;
  stack: string;
  source?: Record<string, unknown>;
  columns?: Record<string, unknown>;
}

export interface ElkSearchToolResult {
  rows: ElkLogRow[];
  total: number;
  index: string;
  took: number;
  notes: string[];
}

export interface ElkAggBucket {
  label: string;
  count: number;
  top?: Array<{ label: string; count: number }>;
}

export interface ElkAggToolResult {
  trend: boolean;
  notes: string[];
  buckets: ElkAggBucket[];
}

export interface ElkIndexInfo {
  name: string;
  docs: number | string;
  size: string;
  health: string;
}

export interface ElkIndicesToolResult {
  indices: ElkIndexInfo[];
}

export interface ElkFieldsToolResult {
  fields: Array<[string, string]>;
}

export interface CodeLocateToolResult {
  text: string;
  repo?: string;
  branch?: string;
  commit?: string;
  module?: string;
  alignment?: string;
}

export interface TextToolResult {
  text: string;
}
