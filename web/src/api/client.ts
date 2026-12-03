/**
 * Typed HTTP client for all /api/admin/* endpoints.
 * Authenticates exclusively via HttpOnly SameSite=Strict Session Cookie (credentials: 'same-origin').
 */

import type {
  AdminTask,
  AdminToolName,
  AuditLogQuery,
  AuditLogResponse,
  AuthStatusResponse,
  CallsLogQuery,
  CallsLogResponse,
  ChangePasswordRequest,
  ChangePasswordResponse,
  CloneRepoRequest,
  CreateTokenRequest,
  DeleteTokenRequest,
  DeleteTokenResponse,
  DeleteWorktreeRequest,
  DeleteWorktreeResponse,
  DoctorRequest,
  ElkEnvDeleteResponse,
  ElkEnvMutationResponse,
  ElkEnvSaveRequest,
  ElkEnvTestResponse,
  ElkEnvsConfigResponse,
  GcDryRunRequest,
  GcDryRunResponse,
  GcExecuteRequest,
  LoginRequest,
  LogoutResponse,
  MeResponse,
  OpLogFileResponse,
  OpLogFilesResponse,
  OverviewResponse,
  PatchTokenRequest,
  PrepareCodeRequest,
  RebuildIndexRequest,
  SetupRequest,
  StorageSnapshot,
  TasksListResponse,
  TokenMutationResponse,
  TokensListResponse,
} from '@/types/api';

const API_BASE = '/api/admin';

export class ApiError extends Error {
  readonly status: number;
  readonly auditWarning: string | null;
  readonly retryAfter: number | null;
  readonly rpcCode: number | null;
  readonly raw: unknown;

  constructor(
    status: number,
    message: string,
    opts?: {
      auditWarning?: string | null;
      retryAfter?: number | null;
      rpcCode?: number | null;
      raw?: unknown;
    },
  ) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.auditWarning = opts?.auditWarning ?? null;
    this.retryAfter = opts?.retryAfter ?? null;
    this.rpcCode = opts?.rpcCode ?? null;
    this.raw = opts?.raw;
  }
}

let unauthorizedHandler: ((err: ApiError) => void) | null = null;

export function registerUnauthorizedHandler(fn: (err: ApiError) => void): void {
  unauthorizedHandler = fn;
}

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE' | 'PUT';
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
  skipUnauthorizedHook?: boolean;
  signal?: AbortSignal;
}

function buildUrl(
  path: string,
  query?: Record<string, string | number | boolean | undefined | null>,
): string {
  const url = `${API_BASE}${path}`;
  if (!query) return url;
  const params = new URLSearchParams();
  for (const [k, v] of Object.entries(query)) {
    if (v === undefined || v === null || v === '') continue;
    params.set(k, String(v));
  }
  const qs = params.toString();
  return qs ? `${url}?${qs}` : url;
}

function parseErrorPayload(
  status: number,
  statusText: string,
  payload: unknown,
  retryAfterHeader: string | null,
): ApiError {
  const headerRetry = retryAfterHeader ? Number.parseInt(retryAfterHeader, 10) : null;
  let parsedRetry =
    headerRetry !== null && Number.isFinite(headerRetry) && headerRetry > 0 ? headerRetry : null;

  if (payload && typeof payload === 'object') {
    const obj = payload as Record<string, unknown>;
    const auditWarning =
      typeof obj.audit_warning === 'string' ? obj.audit_warning : null;
    if (
      parsedRetry === null &&
      typeof obj.retry_after === 'number' &&
      Number.isFinite(obj.retry_after) &&
      obj.retry_after > 0
    ) {
      parsedRetry = Math.ceil(obj.retry_after);
    }

    // 1. Admin API shape: { error: string, audit_warning?: string | null, retry_after?: number }
    if (typeof obj.error === 'string' && obj.error.trim()) {
      return new ApiError(status, obj.error, {
        auditWarning,
        retryAfter: parsedRetry,
        raw: payload,
      });
    }

    // 2. JSON-RPC pre-dispatch shape: { jsonrpc: "2.0", error: { code, message } }
    if (obj.error && typeof obj.error === 'object') {
      const rpcErr = obj.error as Record<string, unknown>;
      const msg =
        typeof rpcErr.message === 'string' && rpcErr.message.trim()
          ? rpcErr.message
          : `HTTP ${status} ${statusText}`;
      const rpcCode = typeof rpcErr.code === 'number' ? rpcErr.code : null;
      return new ApiError(status, msg, {
        auditWarning,
        retryAfter: parsedRetry,
        rpcCode,
        raw: payload,
      });
    }
  }

  if (typeof payload === 'string' && payload.trim()) {
    return new ApiError(status, payload.trim(), {
      retryAfter: parsedRetry,
      raw: payload,
    });
  }

  return new ApiError(status, `请求失败 (HTTP ${status} ${statusText})`.trim(), {
    retryAfter: parsedRetry,
    raw: payload,
  });
}

export async function adminFetch<T>(
  path: string,
  options: RequestOptions = {},
): Promise<T> {
  const method = options.method ?? 'GET';
  const headers: Record<string, string> = {
    Accept: 'application/json',
  };
  let bodyStr: string | undefined;
  if (options.body !== undefined) {
    headers['Content-Type'] = 'application/json; charset=utf-8';
    bodyStr = JSON.stringify(options.body);
  }

  const res = await fetch(buildUrl(path, options.query), {
    method,
    headers,
    body: bodyStr,
    credentials: 'same-origin',
    cache: 'no-store',
    signal: options.signal,
  });

  const contentType = res.headers.get('content-type') || '';
  let payload: unknown = null;
  if (contentType.includes('application/json')) {
    try {
      payload = await res.json();
    } catch {
      payload = null;
    }
  } else {
    try {
      const txt = await res.text();
      payload = txt || null;
    } catch {
      payload = null;
    }
  }

  if (!res.ok) {
    const apiErr = parseErrorPayload(
      res.status,
      res.statusText,
      payload,
      res.headers.get('retry-after'),
    );
    if (res.status === 401 && !options.skipUnauthorizedHook && unauthorizedHandler) {
      unauthorizedHandler(apiErr);
    }
    throw apiErr;
  }

  return payload as T;
}

export function formatApiError(err: unknown, fallback = '操作失败'): string {
  if (err instanceof ApiError) {
    if (err.status === 429 && err.retryAfter) {
      return `${err.message}（请 ${err.retryAfter}s 后重试）`;
    }
    return err.message || fallback;
  }
  if (err instanceof Error && err.message) {
    return err.message;
  }
  return fallback;
}

/* ===== Auth Endpoints ===== */

// GET /api/admin/auth/status
export function getAuthStatus(): Promise<AuthStatusResponse> {
  return adminFetch<AuthStatusResponse>('/auth/status', {
    skipUnauthorizedHook: true,
  });
}

// POST /api/admin/auth/setup
export function authSetup(req: SetupRequest): Promise<MeResponse> {
  return adminFetch<MeResponse>('/auth/setup', {
    method: 'POST',
    body: req,
    skipUnauthorizedHook: true,
  });
}

// POST /api/admin/auth/login
export function authLogin(req: LoginRequest): Promise<MeResponse> {
  return adminFetch<MeResponse>('/auth/login', {
    method: 'POST',
    body: req,
    skipUnauthorizedHook: true,
  });
}

// POST /api/admin/auth/logout
export function authLogout(): Promise<LogoutResponse> {
  return adminFetch<LogoutResponse>('/auth/logout', {
    method: 'POST',
    body: {},
    skipUnauthorizedHook: true,
  });
}

// POST /api/admin/auth/password
export function changeAdminPassword(
  req: ChangePasswordRequest,
): Promise<ChangePasswordResponse> {
  return adminFetch<ChangePasswordResponse>('/auth/password', {
    method: 'POST',
    body: req,
  });
}

/* ===== Admin Console Endpoint Typed Wrappers ===== */

// 1. GET /api/admin/me
export function getMe(opts?: { skipUnauthorizedHook?: boolean }): Promise<MeResponse> {
  return adminFetch<MeResponse>('/me', {
    skipUnauthorizedHook: opts?.skipUnauthorizedHook ?? false,
  });
}

// 2. GET /api/admin/overview
export function getOverview(refresh = false): Promise<OverviewResponse> {
  return adminFetch<OverviewResponse>('/overview', {
    query: refresh ? { refresh: '1' } : undefined,
  });
}

// 3. GET /api/admin/storage
export function getStorage(refresh = false): Promise<StorageSnapshot> {
  return adminFetch<StorageSnapshot>('/storage', {
    query: refresh ? { refresh: '1' } : undefined,
  });
}

// 4. DELETE /api/admin/storage/worktree
export function deleteWorktree(
  req: DeleteWorktreeRequest,
): Promise<DeleteWorktreeResponse> {
  return adminFetch<DeleteWorktreeResponse>('/storage/worktree', {
    method: 'DELETE',
    body: req,
  });
}

// 5a. POST /api/admin/storage/gc (dry_run=true)
export function gcDryRun(req: Omit<GcDryRunRequest, 'dry_run'> = {}): Promise<GcDryRunResponse> {
  return adminFetch<GcDryRunResponse>('/storage/gc', {
    method: 'POST',
    body: { ...req, dry_run: true },
  });
}

// 5b. POST /api/admin/storage/gc (execute confirmed)
export function gcExecute(req: GcExecuteRequest): Promise<AdminTask> {
  return adminFetch<AdminTask>('/storage/gc', {
    method: 'POST',
    body: { ...req, dry_run: false },
  });
}

// 6. POST /api/admin/storage/index
export function rebuildIndex(req: RebuildIndexRequest): Promise<AdminTask> {
  return adminFetch<AdminTask>('/storage/index', {
    method: 'POST',
    body: req,
  });
}

// 7. POST /api/admin/code/prepare
export function prepareCode(req: PrepareCodeRequest): Promise<AdminTask> {
  return adminFetch<AdminTask>('/code/prepare', {
    method: 'POST',
    body: req,
  });
}

// 8. POST /api/admin/repos/clone
export function cloneRepo(req: CloneRepoRequest): Promise<AdminTask> {
  return adminFetch<AdminTask>('/repos/clone', {
    method: 'POST',
    body: req,
  });
}

// 9. POST /api/admin/repos/sync
export function syncRepos(): Promise<AdminTask> {
  return adminFetch<AdminTask>('/repos/sync', {
    method: 'POST',
    body: {},
  });
}

// 10. POST /api/admin/doctor
export function runDoctor(req: DoctorRequest = {}): Promise<AdminTask> {
  return adminFetch<AdminTask>('/doctor', {
    method: 'POST',
    body: req,
  });
}

// 11. GET /api/admin/tasks
export function getTasks(): Promise<TasksListResponse> {
  return adminFetch<TasksListResponse>('/tasks');
}

// 12. GET /api/admin/tasks/:id
export function getTask(taskId: string): Promise<AdminTask> {
  return adminFetch<AdminTask>(`/tasks/${encodeURIComponent(taskId)}`);
}

// 13. GET /api/admin/tokens
export function getTokens(): Promise<TokensListResponse> {
  return adminFetch<TokensListResponse>('/tokens');
}

// 14. POST /api/admin/tokens
export function createToken(req: CreateTokenRequest): Promise<TokenMutationResponse> {
  return adminFetch<TokenMutationResponse>('/tokens', {
    method: 'POST',
    body: req,
  });
}

// 15. PATCH /api/admin/tokens/:name
export function patchToken(
  name: string,
  req: PatchTokenRequest,
): Promise<TokenMutationResponse> {
  return adminFetch<TokenMutationResponse>(`/tokens/${encodeURIComponent(name)}`, {
    method: 'PATCH',
    body: req,
  });
}

// 16. DELETE /api/admin/tokens/:name
export function deleteToken(
  name: string,
  req: DeleteTokenRequest = {},
): Promise<DeleteTokenResponse> {
  return adminFetch<DeleteTokenResponse>(`/tokens/${encodeURIComponent(name)}`, {
    method: 'DELETE',
    body: req,
  });
}

// 17. GET /api/admin/logs/calls
export function getCallsLogs(query: CallsLogQuery = {}): Promise<CallsLogResponse> {
  return adminFetch<CallsLogResponse>('/logs/calls', {
    query: query as Record<string, string | number | boolean | undefined>,
  });
}

// 18. GET /api/admin/logs/audit
export function getAuditLogs(query: AuditLogQuery = {}): Promise<AuditLogResponse> {
  return adminFetch<AuditLogResponse>('/logs/audit', {
    query: query as Record<string, string | number | boolean | undefined>,
  });
}

// 19a. GET /api/admin/logs/files
export function getOpLogFiles(): Promise<OpLogFilesResponse> {
  return adminFetch<OpLogFilesResponse>('/logs/files');
}

// 19b. GET /api/admin/logs/file
export function getOpLogFile(params: {
  name: string;
  lines?: number;
  grep?: string;
}): Promise<OpLogFileResponse> {
  return adminFetch<OpLogFileResponse>('/logs/file', {
    query: {
      name: params.name,
      lines: params.lines ?? 200,
      grep: params.grep || undefined,
    },
  });
}

// 20. POST /api/admin/tool
export function invokeAdminTool<T = unknown>(
  name: AdminToolName,
  args: Record<string, unknown> = {},
): Promise<T> {
  return adminFetch<T>('/tool', {
    method: 'POST',
    body: {
      name,
      arguments: args,
    },
  });
}

// 21. ELK Environments Management (/api/admin/elk/envs)
export function getElkEnvsConfig(): Promise<ElkEnvsConfigResponse> {
  return adminFetch<ElkEnvsConfigResponse>('/elk/envs');
}

export function createElkEnv(req: ElkEnvSaveRequest): Promise<ElkEnvMutationResponse> {
  return adminFetch<ElkEnvMutationResponse>('/elk/envs', {
    method: 'POST',
    body: req,
  });
}

export function updateElkEnv(
  name: string,
  req: ElkEnvSaveRequest,
): Promise<ElkEnvMutationResponse> {
  return adminFetch<ElkEnvMutationResponse>(`/elk/envs/${encodeURIComponent(name)}`, {
    method: 'PATCH',
    body: req,
  });
}

export function deleteElkEnv(name: string): Promise<ElkEnvDeleteResponse> {
  return adminFetch<ElkEnvDeleteResponse>(`/elk/envs/${encodeURIComponent(name)}`, {
    method: 'DELETE',
    body: {},
  });
}

export function testElkEnv(req: ElkEnvSaveRequest): Promise<ElkEnvTestResponse> {
  return adminFetch<ElkEnvTestResponse>('/elk/envs/test', {
    method: 'POST',
    body: req,
  });
}
