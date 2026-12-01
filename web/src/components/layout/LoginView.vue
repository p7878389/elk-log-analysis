<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { ApiError, formatApiError } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useTheme } from '@/composables/useTheme';
import { useToast } from '@/composables/useToast';

const LAST_USERNAME_KEY = 'elk_admin_last_username';
const RESET_PASSWORD_CMD =
  'docker compose exec elk-mcp python /app/scripts/mcp_http.py admin-user reset-password admin';
const INIT_PASSWORD_CMD =
  'docker compose exec elk-mcp python /app/scripts/mcp_http.py admin-user set-password admin --generate --must-change';

const {
  authenticated,
  mustChangePassword,
  user,
  submitting,
  authError,
  authConfigured,
  sessionExpiredReason,
  serverVersion,
  sessionTtlSec,
  writeEnabled,
  writeHint,
  pendingCurrentPassword,
  login,
  changePassword,
  logout,
  clearAuthError,
} = useAuth();
const { theme, toggleTheme } = useTheme();
const { showToast, copyText } = useToast();

// Standard login state
const username = ref('');
const password = ref('');
const rememberUsername = ref(true);
const showPassword = ref(false);
const capsLockOn = ref(false);
const showForgot = ref(false);
const rateLimitRemaining = ref(0);
let countdownTimer: ReturnType<typeof setInterval> | null = null;

// Forced first-login password change state
const forceCurrentPwd = ref('');
const forceNewPwd = ref('');
const forceConfirmPwd = ref('');
const forceSubmitting = ref(false);
const forceError = ref<string | null>(null);

const isForcedChange = computed(
  () => authenticated.value && mustChangePassword.value,
);

const sessionTtlLabel = computed(() => {
  const sec = sessionTtlSec.value;
  if (sec >= 3600) {
    const hrs = sec / 3600;
    return Number.isInteger(hrs)
      ? `会话有效期 ${hrs} 小时`
      : `会话有效期 ${hrs.toFixed(1)} 小时`;
  }
  const mins = Math.max(1, Math.round(sec / 60));
  return `会话有效期 ${mins} 分钟`;
});

const pwdStrength = computed(() => {
  const v = forceNewPwd.value;
  if (!v) {
    return { label: '待输入', toneClass: 'muted' };
  }
  let score = 0;
  if (v.length >= 10) score += 1;
  if (/[a-z]/.test(v) && /[A-Z]/.test(v)) score += 1;
  if (/\d/.test(v)) score += 1;
  if (/[^A-Za-z0-9]/.test(v)) score += 1;
  if (score <= 1) return { label: '较弱', toneClass: 'text-error' };
  if (score === 2) return { label: '中等', toneClass: 'text-warning' };
  if (score === 3) return { label: '良好', toneClass: 'text-info' };
  return { label: '强', toneClass: 'text-success' };
});

const pwdPolicyOk = computed(
  () =>
    forceNewPwd.value.length >= 10 &&
    /[A-Za-z]/.test(forceNewPwd.value) &&
    /\d/.test(forceNewPwd.value),
);

function stopCountdown(): void {
  if (countdownTimer !== null) {
    clearInterval(countdownTimer);
    countdownTimer = null;
  }
  rateLimitRemaining.value = 0;
}

function startCountdown(seconds: number): void {
  stopCountdown();
  const initial = Math.max(1, Math.ceil(seconds));
  rateLimitRemaining.value = initial;
  countdownTimer = setInterval(() => {
    if (rateLimitRemaining.value <= 1) {
      stopCountdown();
      clearAuthError();
      return;
    }
    rateLimitRemaining.value -= 1;
  }, 1000);
}

function loadRememberedUsername(): void {
  try {
    const saved = window.localStorage.getItem(LAST_USERNAME_KEY);
    if (saved) {
      username.value = saved;
      rememberUsername.value = true;
    }
  } catch {
    // localStorage unavailable
  }
}

function persistRememberedUsername(userText: string): void {
  try {
    if (rememberUsername.value && userText) {
      window.localStorage.setItem(LAST_USERNAME_KEY, userText);
    } else {
      window.localStorage.removeItem(LAST_USERNAME_KEY);
    }
  } catch {
    // localStorage unavailable
  }
}

function checkCapsLock(e: KeyboardEvent): void {
  if (typeof e.getModifierState === 'function') {
    capsLockOn.value = e.getModifierState('CapsLock');
  }
}

watch(
  [isForcedChange, pendingCurrentPassword],
  ([forced, prefill]) => {
    if (forced) {
      forceError.value = null;
      forceCurrentPwd.value = prefill || '';
      forceNewPwd.value = '';
      forceConfirmPwd.value = '';
    }
  },
  { immediate: true },
);

async function onLoginSubmit(): Promise<void> {
  if (rateLimitRemaining.value > 0 || submitting.value) return;
  const trimmedUser = username.value.trim();
  persistRememberedUsername(trimmedUser);
  try {
    const info = await login(trimmedUser, password.value);
    password.value = '';
    capsLockOn.value = false;
    stopCountdown();
    if (info.must_change_password) {
      showToast('首次登录，请先修改初始管理员密码');
    } else {
      showToast(`欢迎回来，${info.user.name}`);
    }
  } catch (err) {
    if (err instanceof ApiError && err.status === 429 && err.retryAfter) {
      startCountdown(err.retryAfter);
    }
  }
}

async function onForceChangePassword(): Promise<void> {
  forceError.value = null;
  if (!writeEnabled.value) {
    forceError.value =
      writeHint.value || '当前控制台为只读模式，请配置允许的 Origin 后再修改密码';
    return;
  }
  if (!forceCurrentPwd.value) {
    forceError.value = '请输入当前初始密码';
    return;
  }
  if (forceNewPwd.value.length < 10) {
    forceError.value = '新密码长度至少 10 位';
    return;
  }
  if (!/[A-Za-z]/.test(forceNewPwd.value) || !/\d/.test(forceNewPwd.value)) {
    forceError.value = '新密码必须同时包含英文字母与数字';
    return;
  }
  if (forceNewPwd.value !== forceConfirmPwd.value) {
    forceError.value = '两次输入的新密码不一致';
    return;
  }

  forceSubmitting.value = true;
  try {
    await changePassword(forceCurrentPwd.value, forceNewPwd.value);
    forceCurrentPwd.value = '';
    forceNewPwd.value = '';
    forceConfirmPwd.value = '';
    showToast('初始密码已修改，欢迎进入控制台');
  } catch (err) {
    forceError.value = formatApiError(err, '修改密码失败，请确认当前密码正确');
  } finally {
    forceSubmitting.value = false;
  }
}

async function onForceLogout(): Promise<void> {
  forceCurrentPwd.value = '';
  forceNewPwd.value = '';
  forceConfirmPwd.value = '';
  forceError.value = null;
  await logout();
}

onMounted(() => {
  loadRememberedUsername();
});

onBeforeUnmount(() => {
  stopCountdown();
});
</script>

<template>
  <section id="login-view" class="login-screen">
    <!-- Forced First-Login Password Change Card -->
    <div v-if="isForcedChange" id="first-login-card" class="login-card">
      <div class="login-card-body">
        <div class="stack-sm">
          <div>
            <StatusBadge tone="warning">首次登录安全要求</StatusBadge>
          </div>
          <h1 class="login-title mt-1">修改初始管理员密码</h1>
          <p class="muted text-sm">
            当前账号 <span class="mono text-fg font-medium">{{ user?.name || 'admin' }}</span>
            使用的是初始密码，请修改后进入控制台。
          </p>
        </div>

        <NoticeBanner v-if="!writeEnabled" tone="warn">
          <span>
            {{ writeHint || '当前控制台为只读模式（Origin 写保护未就绪），请配置 ELK_HTTP_ADMIN_ORIGIN 或 ELK_DOMAIN 后重试。' }}
          </span>
        </NoticeBanner>

        <NoticeBanner v-if="forceError" tone="error">
          <span>{{ forceError }}</span>
        </NoticeBanner>

        <form class="stack" @submit.prevent="onForceChangePassword">
          <div class="field">
            <label class="field-label" for="force-current-password">当前初始密码</label>
            <input
              id="force-current-password"
              v-model="forceCurrentPwd"
              type="password"
              autocomplete="current-password"
              placeholder="输入当前登录密码"
              :disabled="forceSubmitting"
              required
            />
          </div>

          <div class="field">
            <label class="field-label" for="force-new-password">
              新密码（至少 10 位，含字母与数字）
            </label>
            <input
              id="force-new-password"
              v-model="forceNewPwd"
              type="password"
              autocomplete="new-password"
              placeholder="输入新密码"
              :disabled="forceSubmitting"
              required
            />
          </div>

          <div class="field">
            <label class="field-label" for="force-confirm-password">确认新密码</label>
            <input
              id="force-confirm-password"
              v-model="forceConfirmPwd"
              type="password"
              autocomplete="new-password"
              placeholder="再次输入新密码"
              :disabled="forceSubmitting"
              required
            />
          </div>

          <div class="row text-xs muted">
            <span>
              密码强度：
              <strong :class="pwdStrength.toneClass">{{ pwdStrength.label }}</strong>
              <span v-if="forceNewPwd && !pwdPolicyOk" class="text-warning">（需≥10位且含字母与数字）</span>
            </span>
            <span class="num">{{ forceNewPwd.length }} / 10+ 字符</span>
          </div>

          <button
            id="force-change-pwd-btn"
            type="submit"
            class="btn btn-primary btn-lg-full"
            :disabled="forceSubmitting || !writeEnabled"
          >
            {{ forceSubmitting ? '正在保存...' : '保存新密码并进入控制台' }}
          </button>
        </form>
      </div>

      <div class="login-card-foot">
        <span class="muted text-xs">修改后将自动注销其他设备会话</span>
        <button
          id="force-logout-btn"
          type="button"
          class="btn-link text-xs"
          @click="onForceLogout"
        >
          退出登录
        </button>
      </div>
    </div>

    <!-- Standard System Account + Password Login Card -->
    <div v-else id="login-card" class="login-card">
      <div class="login-card-body">
        <div class="row items-start">
          <div class="flex gap-2-5">
            <div class="brand-mark brand-mark-lg">E</div>
            <div class="stack-xs">
              <div class="flex gap-1-5">
                <span class="brand-name brand-name-lg">elk-mcp</span>
                <StatusBadge mono>v{{ serverVersion }}</StatusBadge>
              </div>
              <span class="muted text-xs">ELK 日志与代码排障控制台</span>
            </div>
          </div>
          <StatusBadge v-if="authConfigured" tone="success" dot>服务在线</StatusBadge>
          <StatusBadge v-else tone="warning" dot>待初始化</StatusBadge>
        </div>

        <div class="stack-xs">
          <h1 class="login-title">管理员登录</h1>
          <p class="muted text-sm">
            请使用系统管理员账号与密码登录（不再使用 MCP Token）
          </p>
        </div>

        <NoticeBanner v-if="!authConfigured" tone="warn">
          <div class="stack-xs">
            <span>尚未初始化系统管理员账号，请在部署服务器执行以下命令：</span>
            <code class="mono text-xs">{{ INIT_PASSWORD_CMD }}</code>
          </div>
          <template #actions>
            <button
              type="button"
              class="btn btn-sm"
              @click="copyText(INIT_PASSWORD_CMD, '初始化命令')"
            >
              复制
            </button>
          </template>
        </NoticeBanner>

        <NoticeBanner v-if="sessionExpiredReason" tone="warn">
          <span>{{ sessionExpiredReason }}</span>
        </NoticeBanner>

        <NoticeBanner v-if="rateLimitRemaining > 0" tone="warn">
          <span class="num">
            登录失败次数过多，已触发安全限流，请 {{ rateLimitRemaining }} 秒后重试。
          </span>
        </NoticeBanner>

        <NoticeBanner v-else-if="authError" tone="error">
          <span>{{ authError }}</span>
        </NoticeBanner>

        <form class="stack" @submit.prevent="onLoginSubmit">
          <div class="field">
            <label class="field-label" for="username-input">管理员账号</label>
            <input
              id="username-input"
              v-model="username"
              type="text"
              autocomplete="username"
              placeholder="请输入用户名，如 admin"
              :disabled="submitting"
              required
            />
          </div>

          <div class="field">
            <div class="row">
              <label class="field-label" for="password-input">登录密码</label>
              <button
                type="button"
                class="btn-link text-xs"
                @click="showForgot = !showForgot"
              >
                忘记密码？
              </button>
            </div>
            <div class="input-password-wrap">
              <input
                id="password-input"
                v-model="password"
                :type="showPassword ? 'text' : 'password'"
                class="input-password"
                autocomplete="current-password"
                placeholder="请输入系统登录密码"
                :disabled="submitting"
                required
                @keyup="checkCapsLock"
                @keydown="checkCapsLock"
              />
              <button
                type="button"
                class="input-password-toggle"
                :aria-label="showPassword ? '隐藏密码' : '显示密码'"
                @click="showPassword = !showPassword"
              >
                {{ showPassword ? '隐藏' : '显示' }}
              </button>
            </div>
            <div v-if="capsLockOn" class="capslock-hint">
              检测到已开启大写锁定（Caps Lock）
            </div>
          </div>

          <div v-if="showForgot" class="forgot-panel">
            <div class="row">
              <span class="font-medium text-fg text-sm">在部署服务器上重置管理员密码</span>
              <button
                type="button"
                class="btn btn-sm"
                @click="copyText(RESET_PASSWORD_CMD, '重置密码命令')"
              >
                <AppIcon name="copy" size="sm" />
                <span>复制命令</span>
              </button>
            </div>
            <p class="muted text-xs">
              管理员密码以 scrypt 加盐哈希存储，无法反查，请执行以下命令重置：
            </p>
            <div class="terminal terminal-compact">{{ RESET_PASSWORD_CMD }}</div>
          </div>

          <div class="row pt-1">
            <label class="check-label">
              <input v-model="rememberUsername" type="checkbox" />
              <span>记住账号名</span>
            </label>
            <span class="muted text-xs">{{ sessionTtlLabel }}</span>
          </div>

          <button
            id="login-btn"
            type="submit"
            class="btn btn-primary btn-lg-full num"
            :disabled="submitting || rateLimitRemaining > 0"
          >
            {{
              rateLimitRemaining > 0
                ? `请等待 ${rateLimitRemaining}s`
                : submitting
                  ? '正在登录...'
                  : '登录控制台'
            }}
          </button>
        </form>
      </div>

      <div class="login-card-foot">
        <div class="flex gap-1-5 muted text-xs">
          <svg
            class="ico ico-sm"
            viewBox="0 0 24 24"
            aria-hidden="true"
          >
            <rect x="3" y="11" width="18" height="11" rx="2" />
            <path d="M7 11V7a5 5 0 0 1 10 0v4" />
          </svg>
          <span>HttpOnly Cookie 会话 · 前端不接触密钥</span>
        </div>
        <button type="button" class="btn-link text-xs" @click="toggleTheme">
          {{ theme === 'dark' ? '浅色主题' : '深色主题' }}
        </button>
      </div>
    </div>
  </section>
</template>
