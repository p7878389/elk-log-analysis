<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SegmentedControl from '@/components/ui/SegmentedControl.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import { useToast } from '@/composables/useToast';
import type { DrawerPayloadMap, SegmentedOption } from '@/types/ui';

const props = defineProps<{
  payload: DrawerPayloadMap['token-reveal'];
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { copyText } = useToast();

const clientKeys = computed<string[]>(() =>
  Object.keys(props.payload.clients ?? {}),
);

const clientOptions = computed<SegmentedOption<string>[]>(() =>
  clientKeys.value.map((k) => ({ value: k, label: k })),
);

const selectedClient = ref('');

watch(
  clientKeys,
  (keys) => {
    if (keys.length === 0) {
      selectedClient.value = '';
    } else if (!keys.includes(selectedClient.value)) {
      selectedClient.value = keys[0];
    }
  },
  { immediate: true },
);

const activeClientSnippet = computed(() => {
  if (!selectedClient.value || !props.payload.clients) return '';
  return props.payload.clients[selectedClient.value] ?? '';
});

const formattedTokensSnippet = computed(() => {
  if (!props.payload.snippet) return '';
  return JSON.stringify(props.payload.snippet, null, 2);
});
</script>

<template>
  <SlideDrawer
    embedded
    :title="payload.applied ? '一次性凭据已生成' : '已生成配置片段（未自动写入）'"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <NoticeBanner v-if="payload.applied" tone="success">
      <span>
        成员 <strong class="mono">{{ payload.name }}</strong> 的新 Token 已写入并热生效。明文仅展示这一次，请私密发给对方。
      </span>
    </NoticeBanner>

    <NoticeBanner v-else tone="warn">
      <span>
        当前 <span class="mono">tokens.json</span> 未开启自动写入，成员 <strong class="mono">{{ payload.name }}</strong> 的变更尚未生效。请手动将下方配置片段加入 <span class="mono">tokens.json</span>。
      </span>
    </NoticeBanner>

    <div v-if="payload.token" class="stack-sm">
      <div class="row">
        <h3>一次性明文 Token</h3>
        <button
          type="button"
          class="btn btn-sm"
          @click="copyText(payload.token, ' Token')"
        >
          <AppIcon name="copy" size="sm" />
          <span>复制 Token</span>
        </button>
      </div>
      <CodeViewer :content="payload.token" wrap />
    </div>

    <div v-if="clientOptions.length > 0" class="stack-sm">
      <div class="row">
        <h3>客户端接入片段</h3>
        <SegmentedControl
          v-model="selectedClient"
          :options="clientOptions"
          compact
        />
      </div>
      <CodeViewer :content="activeClientSnippet" />
    </div>

    <div v-if="!payload.applied && formattedTokensSnippet" class="stack-sm">
      <div class="row">
        <h3>tokens.json 配置片段（仅含 SHA-256）</h3>
        <button
          type="button"
          class="btn btn-sm"
          @click="copyText(formattedTokensSnippet, ' tokens.json 片段')"
        >
          <AppIcon name="copy" size="sm" />
          <span>复制片段</span>
        </button>
      </div>
      <CodeViewer :content="formattedTokensSnippet" />
    </div>

    <template #footer>
      <button
        v-if="activeClientSnippet"
        type="button"
        class="btn"
        @click="copyText(activeClientSnippet, ` ${selectedClient} 接入配置`)"
      >
        <AppIcon name="copy" size="sm" />
        <span>复制接入配置</span>
      </button>
      <button
        v-else-if="!payload.applied && formattedTokensSnippet"
        type="button"
        class="btn"
        @click="copyText(formattedTokensSnippet, ' tokens.json 片段')"
      >
        <AppIcon name="copy" size="sm" />
        <span>复制配置片段</span>
      </button>
      <button type="button" class="btn btn-primary" @click="emit('close')">
        我已保存，完成
      </button>
    </template>
  </SlideDrawer>
</template>
