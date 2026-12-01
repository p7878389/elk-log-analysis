<script setup lang="ts">
import { ref } from 'vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useTheme } from '@/composables/useTheme';
import { useToast } from '@/composables/useToast';

const { login, checking, authError, sessionExpiredReason, serverVersion } = useAuth();
const { theme, toggleTheme } = useTheme();
const { showToast } = useToast();

const tokenInput = ref('');

async function onSubmit(): Promise<void> {
  try {
    const info = await login(tokenInput.value);
    tokenInput.value = '';
    showToast(`已验证管理员 ${info.user.name}`);
  } catch {
    // authError is displayed inline
  }
}
</script>

<template>
  <section id="login-view" class="login-screen">
    <div class="login-box">
      <div class="stack-sm">
        <div class="flex gap-2-5">
          <div class="brand-mark brand-mark-lg">E</div>
          <span class="brand-name brand-name-lg">elk-mcp</span>
          <StatusBadge mono class="ml-auto">v{{ serverVersion }}</StatusBadge>
        </div>
        <div class="mt-2">
          <h1 class="login-title">管理员登录</h1>
          <p class="muted text-base mt-1">
            使用具名管理员（admin=true）的 Bearer Token 进入控制台
          </p>
        </div>
      </div>

      <NoticeBanner v-if="sessionExpiredReason" tone="warn">
        {{ sessionExpiredReason }}
      </NoticeBanner>

      <NoticeBanner v-if="authError" tone="error">
        {{ authError }}
      </NoticeBanner>

      <form class="stack" autocomplete="off" @submit.prevent="onSubmit">
        <div class="field">
          <label class="field-label" for="token-input">Bearer Token</label>
          <input
            id="token-input"
            v-model="tokenInput"
            type="password"
            class="mono"
            placeholder="elk_..."
            autocomplete="off"
            required
          />
        </div>
        <button
          id="login-btn"
          type="submit"
          class="btn btn-primary btn-lg-full"
          :disabled="checking"
        >
          {{ checking ? '正在验证...' : '验证并进入控制台' }}
        </button>
      </form>

      <div class="row login-foot">
        <span class="subtle text-xs">Token 仅存 sessionStorage，关闭标签页即清除</span>
        <button type="button" class="btn-link" @click="toggleTheme">
          {{ theme === 'dark' ? '浅色' : '深色' }}
        </button>
      </div>
    </div>
  </section>
</template>
