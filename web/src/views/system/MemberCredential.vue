<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue';
import { adminFetch, formatApiError } from '@/api/client';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import type { TokenMember } from '@/types/api';

const props = defineProps<{ member: TokenMember }>();
const emit = defineEmits<{ (e: 'saved'): void }>();
const { user, writeEnabled } = useAuth();
const { copyText } = useToast();
const canAccess = computed(() => writeEnabled.value &&
  (!(props.member.prod || props.member.admin) || user.value?.prod) &&
  (!(props.member.code || props.member.admin) || user.value?.code));
const recoverable = ref(props.member.recoverable);
const plain = ref('');
const original = ref('');
const error = ref('');
const busy = ref(false);
const controller = new AbortController();
onBeforeUnmount(() => {
  controller.abort();
  original.value = '';
  plain.value = '';
});

async function request(operation: 'reveal' | 'backfill') {
  busy.value = true;
  error.value = '';
  try {
    const body = { version: props.member.version };
    const result = await adminFetch<{ token?: string }>(
      `/tokens/${encodeURIComponent(props.member.name)}/${operation}`,
      { method: 'POST', signal: controller.signal,
        body: operation === 'backfill' ? { ...body, token: original.value } : body },
    );
    if (controller.signal.aborted) return;
    if (operation === 'backfill') {
      original.value = '';
      recoverable.value = true;
      emit('saved');
    } else {
      plain.value = result.token ?? '';
    }
  } catch (err) {
    if (!controller.signal.aborted) error.value = formatApiError(err);
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <section class="panel panel-pad stack-sm">
    <h3>Token 明文</h3>
    <p v-if="!canAccess" class="muted">当前管理员权限或访问地址不允许查看凭据。</p>
    <template v-else-if="plain">
      <code id="member-token-plain">{{ plain }}</code>
      <div class="flex gap-2">
        <button class="btn btn-sm" @click="copyText(plain, '完整 Token')">复制完整 Token</button>
        <button class="btn btn-sm" @click="plain = ''">隐藏明文</button>
      </div>
    </template>
    <button v-else-if="recoverable" class="btn btn-sm" :disabled="busy" @click="request('reveal')">查看明文</button>
    <form v-else class="stack-sm" @submit.prevent="request('backfill')">
      <label>补录当前 Token 原文
        <input v-model="original" type="password" autocomplete="off" required />
      </label>
      <span class="muted">校验通过后加密保存，现有客户端可继续使用。</span>
      <button class="btn btn-sm" :disabled="busy || !original">校验并保存</button>
    </form>
    <p v-if="error" role="alert">{{ error }}</p>
  </section>
</template>
