<script setup lang="ts">
import { computed, ref } from 'vue';
import { formatApiError } from '@/api/client';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';

defineProps<{
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { user, writeEnabled, writeHint, changePassword } = useAuth();
const { showToast } = useToast();

const currentPassword = ref('');
const newPassword = ref('');
const confirmPassword = ref('');
const submitting = ref(false);
const formError = ref<string | null>(null);

const pwdStrength = computed(() => {
  const v = newPassword.value;
  if (!v) return { label: '待输入', toneClass: 'muted' };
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
    newPassword.value.length >= 10 &&
    /[A-Za-z]/.test(newPassword.value) &&
    /\d/.test(newPassword.value),
);

async function handleSubmit(): Promise<void> {
  formError.value = null;
  if (!writeEnabled.value) {
    formError.value =
      writeHint.value || '当前控制台为只读模式，禁止修改管理员密码';
    return;
  }
  if (!currentPassword.value) {
    formError.value = '请输入当前密码';
    return;
  }
  if (newPassword.value.length < 10) {
    formError.value = '新密码长度至少 10 位';
    return;
  }
  if (!/[A-Za-z]/.test(newPassword.value) || !/\d/.test(newPassword.value)) {
    formError.value = '新密码必须同时包含英文字母与数字';
    return;
  }
  if (newPassword.value !== confirmPassword.value) {
    formError.value = '两次输入的新密码不一致';
    return;
  }

  submitting.value = true;
  try {
    await changePassword(currentPassword.value, newPassword.value);
    currentPassword.value = '';
    newPassword.value = '';
    confirmPassword.value = '';
    showToast('管理员密码已更新，其他设备会话已自动注销');
    emit('close');
  } catch (err) {
    formError.value = formatApiError(err, '修改密码失败，请确认当前密码正确');
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <SlideDrawer
    embedded
    title="修改管理员密码"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <NoticeBanner v-if="!writeEnabled" tone="warn">
      <span>
        {{ writeHint || '当前控制台为只读模式（Origin 写保护未就绪），无法修改密码。' }}
      </span>
    </NoticeBanner>

    <NoticeBanner v-if="formError" tone="error">
      <span>{{ formError }}</span>
    </NoticeBanner>

    <p class="muted text-sm">
      正在修改管理员账号 <strong class="mono text-fg">{{ user?.name || 'admin' }}</strong> 的登录密码。修改成功后，将自动注销该账号在其他设备上的旧会话。
    </p>

    <form id="change-password-form" class="stack" @submit.prevent="handleSubmit">
      <div class="field">
        <label class="field-label" for="drawer-current-password">当前密码</label>
        <input
          id="drawer-current-password"
          v-model="currentPassword"
          type="password"
          autocomplete="current-password"
          placeholder="请输入当前登录密码"
          :disabled="submitting"
          required
        />
      </div>

      <div class="field">
        <label class="field-label" for="drawer-new-password">
          新密码（至少 10 位，含字母与数字）
        </label>
        <input
          id="drawer-new-password"
          v-model="newPassword"
          type="password"
          autocomplete="new-password"
          placeholder="请输入新密码"
          :disabled="submitting"
          required
        />
      </div>

      <div class="field">
        <label class="field-label" for="drawer-confirm-password">确认新密码</label>
        <input
          id="drawer-confirm-password"
          v-model="confirmPassword"
          type="password"
          autocomplete="new-password"
          placeholder="请再次输入新密码"
          :disabled="submitting"
          required
        />
      </div>

      <div class="row text-xs muted">
        <span>
          密码强度：
          <strong :class="pwdStrength.toneClass">{{ pwdStrength.label }}</strong>
          <span v-if="newPassword && !pwdPolicyOk" class="text-warning">（需≥10位且含字母与数字）</span>
        </span>
        <span class="num">{{ newPassword.length }} / 10+ 字符</span>
      </div>
    </form>

    <template #footer>
      <button type="button" class="btn" :disabled="submitting" @click="emit('close')">
        取消
      </button>
      <button
        type="submit"
        form="change-password-form"
        class="btn btn-primary"
        :disabled="submitting || !writeEnabled"
      >
        {{ submitting ? '保存中…' : '保存新密码' }}
      </button>
    </template>
  </SlideDrawer>
</template>
