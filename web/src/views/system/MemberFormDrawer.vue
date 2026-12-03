<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { ApiError, createToken, formatApiError, patchToken } from '@/api/client';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import { useAuth } from '@/composables/useAuth';
import { useNav } from '@/composables/useNav';
import { useToast } from '@/composables/useToast';
import type { DrawerPayloadMap } from '@/types/ui';

const props = defineProps<{
  payload: DrawerPayloadMap['member-form'];
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { user, writeEnabled, tokensStorage } = useAuth();
const { openTokenReveal } = useNav();
const { showToast } = useToast();

const name = ref('');
const code = ref(true);
const prod = ref(false);
const admin = ref(false);
const disabled = ref(false);

const submitting = ref(false);
const formError = ref<string | null>(null);
const conflictDetected = ref(false);
const anchorRef = ref<HTMLElement | null>(null);

watch(formError, async (msg) => {
  if (!msg) return;
  await nextTick();
  const body = anchorRef.value?.closest('.drawer-body');
  if (body instanceof HTMLElement) {
    body.scrollTo({ top: 0, behavior: 'smooth' });
  }
});

const member = computed(() => props.payload.member ?? null);
const isEdit = computed(() => Boolean(member.value));
const isSelf = computed(() =>
  Boolean(member.value && user.value && member.value.name === user.value.name),
);

// Delegation cap: current admin cannot grant prod/code if they themselves lack it
const canToggleCode = computed(() => {
  if (user.value?.code) return true;
  return Boolean(isEdit.value && member.value?.code);
});

const canToggleProd = computed(() => {
  if (user.value?.prod) return true;
  return Boolean(isEdit.value && member.value?.prod);
});

function syncFromPayload(): void {
  const m = props.payload.member;
  formError.value = null;
  conflictDetected.value = false;
  if (m) {
    name.value = m.name;
    code.value = m.code;
    prod.value = m.prod;
    admin.value = m.admin;
    disabled.value = m.disabled;
  } else {
    name.value = '';
    code.value = Boolean(user.value?.code);
    prod.value = false;
    admin.value = false;
    disabled.value = false;
  }
}

watch(
  () => props.payload.member,
  () => {
    syncFromPayload();
  },
  { immediate: true },
);

function handleConflictRefresh(): void {
  props.payload.onSaved?.();
  emit('close');
}

async function handleSubmit(): Promise<void> {
  if (!writeEnabled.value) {
    formError.value = '当前为只读模式，禁止修改成员权限';
    return;
  }

  const trimmedName = name.value.trim();
  if (!isEdit.value && !trimmedName) {
    formError.value = '成员名不能为空';
    return;
  }

  if (isEdit.value && isSelf.value && disabled.value) {
    formError.value = '不能停用当前登录的管理员账号';
    return;
  }

  submitting.value = true;
  formError.value = null;
  conflictDetected.value = false;

  try {
    if (!isEdit.value) {
      const res = await createToken({
        name: trimmedName,
        code: code.value,
        prod: prod.value,
        admin: admin.value,
      });
      props.payload.onSaved?.();
      openTokenReveal({
        name: res.name,
        applied: res.applied,
        token: res.token ?? '',
        code: code.value,
        prod: prod.value,
        admin: admin.value,
        clients: res.clients,
        snippet: res.snippet,
      });
      return;
    }

    const cur = member.value!;
    const res = await patchToken(cur.name, {
      version: cur.version,
      code: code.value,
      prod: prod.value,
      admin: admin.value,
      disabled: disabled.value,
    });
    props.payload.onSaved?.();
    if (!res.applied && res.snippet) {
      openTokenReveal({
        name: res.name,
        applied: false,
        token: res.token ?? '',
        code: code.value,
        prod: prod.value,
        admin: admin.value,
        clients: res.clients,
        snippet: res.snippet,
      });
      return;
    }
    showToast(`已更新成员 ${cur.name} 权限并热生效`);
    emit('close');
  } catch (err) {
    if (err instanceof ApiError && (err.status === 409 || err.status === 428)) {
      conflictDetected.value = true;
      formError.value = formatApiError(err, '成员状态已被其他操作修改或受系统保护');
    } else {
      formError.value = formatApiError(err, isEdit.value ? '更新成员权限失败' : '创建成员失败');
    }
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <SlideDrawer
    embedded
    :title="isEdit ? `编辑成员 · ${member?.name}` : '新增成员 Token'"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <div ref="anchorRef" />

    <NoticeBanner v-if="formError" tone="error">
      <span>{{ formError }}</span>
      <template v-if="conflictDetected" #actions>
        <button type="button" class="btn btn-sm" @click="handleConflictRefresh">
          刷新列表并关闭
        </button>
      </template>
    </NoticeBanner>

    <div class="field">
      <label class="field-label" for="member-form-name">成员名</label>
      <input
        id="member-form-name"
        v-model="name"
        type="text"
        class="mono"
        placeholder="例如 alice、ops-bot"
        :disabled="isEdit || submitting"
        @keyup.enter="handleSubmit"
      />
      <span class="field-hint">
        {{ isEdit ? '成员名不可修改，用于审计归属标识' : '用于调用审计归属，不可与已有成员重名' }}
      </span>
    </div>

    <div class="stack-sm">
      <span class="field-label">权限配置</span>
      <div class="panel">
        <label
          class="panel-list-item"
          :class="{ clickable: canToggleCode, 'opacity-70': !canToggleCode }"
        >
          <div class="stack-xs">
            <strong>查源码 (code)</strong>
            <span class="muted text-sm">
              {{
                canToggleCode
                  ? '允许调用 code_* 与 GitNexus 代码定位代理'
                  : '当前管理员无 code 权限，无法授予（权限委托上限）'
              }}
            </span>
          </div>
          <input
            v-model="code"
            type="checkbox"
            :disabled="!canToggleCode || submitting"
          />
        </label>

        <label
          class="panel-list-item"
          :class="{ clickable: canToggleProd, 'opacity-70': !canToggleProd }"
        >
          <div class="stack-xs">
            <strong>查生产 (prod)</strong>
            <span class="muted text-sm">
              {{
                canToggleProd
                  ? '允许经二次确认后查询生产 ELK（自动脱敏）'
                  : '当前管理员无 prod 权限，无法授予（权限委托上限）'
              }}
            </span>
          </div>
          <input
            v-model="prod"
            type="checkbox"
            :disabled="!canToggleProd || submitting"
          />
        </label>

        <label class="panel-list-item clickable">
          <div class="stack-xs">
            <strong>管理员 (admin)</strong>
            <span class="muted text-sm">
              {{
                isSelf
                  ? '允许登录 Web 控制台与管理成员（系统保护最后一名有效管理员）'
                  : '允许登录 Web 控制台与管理成员、清理存储'
              }}
            </span>
          </div>
          <input
            v-model="admin"
            type="checkbox"
            :disabled="submitting"
          />
        </label>

        <label
          v-if="isEdit"
          class="panel-list-item"
          :class="{ clickable: !isSelf, 'opacity-70': isSelf }"
        >
          <div class="stack-xs">
            <strong class="text-error">停用成员 (disabled)</strong>
            <span class="muted text-sm">
              {{
                isSelf
                  ? '系统禁止停用当前登录的管理员账号'
                  : '立即拒绝该成员所有 MCP 与管理请求'
              }}
            </span>
          </div>
          <input
            v-model="disabled"
            type="checkbox"
            :disabled="isSelf || submitting"
          />
        </label>
      </div>
    </div>

    <p v-if="tokensStorage.writable" class="muted text-sm">
      保存后原子写入 <span class="mono">{{ tokensStorage.path || '/data/tokens.json' }}</span> 并立即热生效，无需重启服务。
    </p>
    <NoticeBanner v-else tone="warn">
      <span>当前 tokens.json 为只读模式，提交后将生成配置片段供手动粘贴生效。</span>
    </NoticeBanner>

    <template #footer>
      <button type="button" class="btn" :disabled="submitting" @click="emit('close')">
        取消
      </button>
      <button
        type="button"
        class="btn btn-primary"
        :disabled="submitting || !writeEnabled"
        @click="handleSubmit"
      >
        {{
          submitting
            ? '提交中…'
            : isEdit
              ? '保存权限'
              : '生成 Token 并保存'
        }}
      </button>
    </template>
  </SlideDrawer>
</template>
