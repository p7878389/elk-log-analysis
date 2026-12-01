import { computed, readonly, ref } from 'vue';
import {
  ApiError,
  clearStoredToken,
  formatApiError,
  getMe,
  getStoredToken,
  registerUnauthorizedHandler,
  setStoredToken,
} from '@/api/client';
import type { AdminUser, MeResponse, TokensStorageInfo, WriteOriginSource } from '@/types/api';

const authenticated = ref(false);
const checking = ref(false);
const me = ref<MeResponse | null>(null);
const restoreError = ref<string | null>(null);
const authError = ref<string | null>(null);
const sessionExpiredReason = ref<string | null>(null);

let initialized = false;

function resetSession(reason?: string): void {
  clearStoredToken();
  authenticated.value = false;
  me.value = null;
  sessionExpiredReason.value = reason ?? null;
}

export function useAuth() {
  if (!initialized) {
    initialized = true;
    registerUnauthorizedHandler((err) => {
      if (authenticated.value) {
        resetSession(err.message || '登录凭据已失效，请重新输入管理员 Token');
      }
    });
  }

  const user = computed<AdminUser | null>(() => me.value?.user ?? null);
  const serverVersion = computed<string>(() => me.value?.server_version ?? '1.0.0');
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

  async function restoreSession(): Promise<boolean> {
    restoreError.value = null;
    const token = getStoredToken();
    if (!token) {
      authenticated.value = false;
      me.value = null;
      return false;
    }
    checking.value = true;
    authError.value = null;
    try {
      const info = await getMe(token);
      me.value = info;
      authenticated.value = true;
      sessionExpiredReason.value = null;
      return true;
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        resetSession(formatApiError(err, '凭据验证失败，请重新登录'));
      } else {
        restoreError.value = formatApiError(err, '恢复会话失败，请重试');
      }
      return false;
    } finally {
      checking.value = false;
    }
  }

  async function login(rawToken: string): Promise<MeResponse> {
    const token = rawToken.trim();
    if (!token) {
      const msg = '请输入管理员 Bearer Token';
      authError.value = msg;
      throw new Error(msg);
    }
    checking.value = true;
    authError.value = null;
    try {
      const info = await getMe(token);
      setStoredToken(token);
      me.value = info;
      authenticated.value = true;
      sessionExpiredReason.value = null;
      return info;
    } catch (err) {
      const msg = formatApiError(err, 'Token 验证失败，请确认具备 admin 权限');
      authError.value = msg;
      clearStoredToken();
      authenticated.value = false;
      me.value = null;
      throw err;
    } finally {
      checking.value = false;
    }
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

  function logout(): void {
    authError.value = null;
    resetSession();
  }

  return {
    authenticated: readonly(authenticated),
    checking: readonly(checking),
    me: readonly(me),
    user,
    serverVersion,
    writeEnabled,
    writeOriginSource,
    writeOrigins,
    writeHint,
    tokensStorage,
    restoreError: readonly(restoreError),
    authError: readonly(authError),
    sessionExpiredReason: readonly(sessionExpiredReason),
    restoreSession,
    login,
    refreshMe,
    logout,
  };
}
