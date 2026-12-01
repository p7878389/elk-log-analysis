import { computed, readonly, ref } from 'vue';
import {
  ApiError,
  authLogin,
  authLogout,
  changeAdminPassword,
  formatApiError,
  getAuthStatus,
  getMe,
  registerUnauthorizedHandler,
} from '@/api/client';
import type {
  AdminUser,
  AuthMode,
  AuthStatusResponse,
  ChangePasswordResponse,
  MeResponse,
  TokensStorageInfo,
  WriteOriginSource,
} from '@/types/api';

const authenticated = ref(false);
const checking = ref(true);
const submitting = ref(false);
const me = ref<MeResponse | null>(null);
const authStatus = ref<AuthStatusResponse | null>(null);
const restoreError = ref<string | null>(null);
const authError = ref<string | null>(null);
const sessionExpiredReason = ref<string | null>(null);
// Kept strictly in memory for forced first-login password change; never persisted.
const pendingCurrentPassword = ref('');

let initialized = false;

function clearLocalSession(reason?: string): void {
  authenticated.value = false;
  me.value = null;
  pendingCurrentPassword.value = '';
  sessionExpiredReason.value = reason ?? null;
}

export function useAuth() {
  if (!initialized) {
    initialized = true;
    registerUnauthorizedHandler((err) => {
      if (authenticated.value) {
        clearLocalSession(err.message || '登录会话已失效，请重新登录');
        void fetchAuthStatus();
      }
    });
  }

  const user = computed<AdminUser | null>(() => me.value?.user ?? null);
  const serverVersion = computed<string>(
    () => me.value?.server_version ?? authStatus.value?.server_version ?? '1.0.0',
  );
  const authConfigured = computed<boolean>(
    () => authStatus.value?.configured ?? true,
  );
  const sessionTtlSec = computed<number>(
    () => me.value?.session_ttl_sec ?? authStatus.value?.session_ttl_sec ?? 28800,
  );
  const authMode = computed<AuthMode>(() => me.value?.auth_mode ?? 'session');
  const mustChangePassword = computed<boolean>(() =>
    Boolean(me.value?.must_change_password),
  );
  const mcpBaseUrl = computed<string>(() => me.value?.mcp_base_url ?? '');
  const gitnexusEnabled = computed<boolean>(() =>
    Boolean(me.value?.gitnexus_enabled),
  );
  const writeEnabled = computed<boolean>(() => me.value?.write_enabled ?? false);
  const writeOriginSource = computed<WriteOriginSource>(
    () => me.value?.write_origin_source ?? 'unconfigured',
  );
  const writeOrigins = computed<string[]>(() => me.value?.write_origins ?? []);
  const writeHint = computed<string>(() => me.value?.write_hint ?? '');
  const tokensStorage = computed<TokensStorageInfo>(
    () =>
      me.value?.tokens_storage ?? {
        writable: false,
        path: '',
        reason: '',
      },
  );

  async function fetchAuthStatus(): Promise<AuthStatusResponse | null> {
    try {
      const status = await getAuthStatus();
      authStatus.value = status;
      return status;
    } catch {
      return null;
    }
  }

  async function init(): Promise<boolean> {
    restoreError.value = null;
    checking.value = true;
    authError.value = null;
    try {
      const info = await getMe({ skipUnauthorizedHook: true });
      me.value = info;
      authenticated.value = true;
      sessionExpiredReason.value = null;
      return true;
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        clearLocalSession();
        await fetchAuthStatus();
      } else {
        restoreError.value = formatApiError(err, '恢复管理员会话失败，请重试');
      }
      return false;
    } finally {
      checking.value = false;
    }
  }

  async function login(rawUsername: string, password: string): Promise<MeResponse> {
    const username = rawUsername.trim();
    if (!username || !password) {
      const msg = '请输入管理员账号与密码';
      authError.value = msg;
      throw new Error(msg);
    }
    submitting.value = true;
    authError.value = null;
    try {
      const info = await authLogin({ username, password });
      me.value = info;
      authenticated.value = true;
      sessionExpiredReason.value = null;
      pendingCurrentPassword.value = info.must_change_password ? password : '';
      return info;
    } catch (err) {
      const msg = formatApiError(err, '账号或密码不正确，请重试');
      authError.value = msg;
      authenticated.value = false;
      me.value = null;
      pendingCurrentPassword.value = '';
      throw err;
    } finally {
      submitting.value = false;
    }
  }

  async function changePassword(
    currentPassword: string,
    newPassword: string,
  ): Promise<ChangePasswordResponse> {
    const res = await changeAdminPassword({
      current_password: currentPassword,
      new_password: newPassword,
    });
    pendingCurrentPassword.value = '';
    if (me.value) {
      me.value = {
        ...me.value,
        must_change_password: Boolean(res.must_change_password),
      };
    }
    await refreshMe();
    return res;
  }

  async function refreshMe(): Promise<MeResponse | null> {
    if (!authenticated.value) return null;
    try {
      const info = await getMe();
      me.value = info;
      return info;
    } catch {
      return null;
    }
  }

  async function logout(): Promise<void> {
    authError.value = null;
    try {
      await authLogout();
    } catch {
      // Clear client state even if server session was already expired
    }
    clearLocalSession();
    void fetchAuthStatus();
  }

  function clearAuthError(): void {
    authError.value = null;
  }

  return {
    authenticated: readonly(authenticated),
    checking: readonly(checking),
    submitting: readonly(submitting),
    me: readonly(me),
    user,
    serverVersion,
    authConfigured,
    sessionTtlSec,
    authMode,
    mustChangePassword,
    mcpBaseUrl,
    gitnexusEnabled,
    writeEnabled,
    writeOriginSource,
    writeOrigins,
    writeHint,
    tokensStorage,
    restoreError: readonly(restoreError),
    authError: readonly(authError),
    sessionExpiredReason: readonly(sessionExpiredReason),
    pendingCurrentPassword: readonly(pendingCurrentPassword),
    init,
    restoreSession: init,
    fetchAuthStatus,
    login,
    changePassword,
    refreshMe,
    logout,
    clearAuthError,
  };
}
