<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { createElkEnv, formatApiError, testElkEnv, updateElkEnv } from '@/api/client';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import type { ElkEnvAuthType, ElkEnvMode, ElkEnvSaveRequest } from '@/types/api';
import type { DrawerPayloadMap } from '@/types/ui';

const ENV_NAME_RE = /^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$/;
const PROD_NAME_RE = /^(prod|production|prd|live|online)$|生产|线上/i;

const props = defineProps<{
  payload: DrawerPayloadMap['env-form'];
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { user, writeEnabled, writeHint } = useAuth();
const { showToast } = useToast();

const name = ref('');
const mode = ref<ElkEnvMode>('kibana');
const url = ref('');
const indexPattern = ref('*');
const tier = ref('');
const aliasesText = ref('');
const branch = ref('');
const authType = ref<ElkEnvAuthType>('none');
const username = ref('');
const password = ref('');
const apiKey = ref('');
const clearSecret = ref(false);
const isDefault = ref(false);
const production = ref(false);
const disabled = ref(false);

const showAdvanced = ref(false);
const verifySsl = ref(true);
const align = ref('');
const caCert = ref('');
const proxy = ref('');
const kibanaSpace = ref('');
const kibanaApi = ref('');
const timeoutText = ref('');
const maxSizeText = ref('');
const maskMode = ref<'auto' | 'true' | 'false'>('auto');
const autoIndexMode = ref<'auto' | 'true' | 'false'>('auto');
const columnsText = ref('');
const followKeysText = ref('');
const relatedText = ref('auto');
const indicesText = ref('');
const fieldsText = ref('');
const serviceMapText = ref('');

const busy = ref(false);
const testing = ref(false);
const errorMessage = ref('');
const testSuccess = ref('');
const anchorRef = ref<HTMLElement | null>(null);

function scrollDrawerBodyTop(): void {
  const body = anchorRef.value?.closest('.drawer-body');
  if (body instanceof HTMLElement) {
    body.scrollTo({ top: 0, behavior: 'smooth' });
  }
}

watch(errorMessage, async (msg) => {
  if (!msg) return;
  await nextTick();
  scrollDrawerBodyTop();
});

function validateJsonMapInline(raw: string, label: string): string {
  const trimmed = raw.trim();
  if (!trimmed) return '';
  try {
    parseJsonMap(raw, label);
    return '';
  } catch (e) {
    return e instanceof Error ? e.message : `${label}格式无效`;
  }
}

const relatedJsonError = computed(() => {
  const relRaw = relatedText.value.trim();
  if (!relRaw || relRaw.toLowerCase() === 'auto' || relRaw.toLowerCase() === 'off') return '';
  return validateJsonMapInline(relRaw, '关联索引 (related)');
});
const indicesJsonError = computed(() => validateJsonMapInline(indicesText.value, '命名索引别名'));
const fieldsJsonError = computed(() => validateJsonMapInline(fieldsText.value, '字段映射覆盖'));
const serviceMapJsonError = computed(() => validateJsonMapInline(serviceMapText.value, '服务→仓库映射'));

const envItem = computed(() => props.payload.env ?? null);
const isEdit = computed(() => Boolean(envItem.value));

const isTierForcedProd = computed(() => {
  const t = tier.value.trim().toLowerCase();
  if (t === 'prod') return true;
  if (!t && PROD_NAME_RE.test(name.value.trim())) return true;
  return false;
});

const effectiveProd = computed(() => production.value || isTierForcedProd.value);
const lacksProdPerm = computed(() => effectiveProd.value && !user.value?.prod);
const writable = computed(() => writeEnabled.value && (!envItem.value || envItem.value.editable));

function formatJsonObj(obj: Record<string, string> | undefined): string {
  if (!obj || Object.keys(obj).length === 0) return '';
  return JSON.stringify(obj, null, 2);
}

function resetFromPayload(): void {
  const e = props.payload.env;
  errorMessage.value = '';
  testSuccess.value = '';
  clearSecret.value = false;
  if (e) {
    name.value = e.name;
    mode.value = e.mode;
    url.value = e.url;
    indexPattern.value = e.index || '*';
    tier.value = e.tier || '';
    aliasesText.value = (e.aliases ?? []).join(', ');
    branch.value = e.branch || '';
    authType.value = e.auth_type || 'none';
    username.value = e.username || '';
    password.value = e.auth_type === 'basic' ? e.secret_ref || '' : '';
    apiKey.value = e.auth_type === 'apikey' ? e.secret_ref || '' : '';
    isDefault.value = e.is_default;
    production.value = e.production;
    disabled.value = e.disabled;
    verifySsl.value = e.verify_ssl;
    align.value = e.align || '';
    caCert.value = e.ca_cert || '';
    proxy.value = e.proxy || '';
    kibanaSpace.value = e.kibana_space || '';
    kibanaApi.value = e.kibana_api || '';
    timeoutText.value = e.timeout !== null && e.timeout !== undefined ? String(e.timeout) : '';
    maxSizeText.value = e.max_size !== null && e.max_size !== undefined ? String(e.max_size) : '';
    maskMode.value = e.mask === true ? 'true' : e.mask === false ? 'false' : 'auto';
    autoIndexMode.value =
      e.auto_index === true ? 'true' : e.auto_index === false ? 'false' : 'auto';
    columnsText.value = (e.columns ?? []).join(', ');
    followKeysText.value = (e.follow_keys ?? []).join(', ');
    relatedText.value =
      typeof e.related === 'string' ? e.related : JSON.stringify(e.related, null, 2);
    indicesText.value = formatJsonObj(e.indices);
    fieldsText.value = formatJsonObj(e.fields);
    serviceMapText.value = formatJsonObj(e.service_map);
    showAdvanced.value = false;
  } else {
    name.value = '';
    mode.value = 'kibana';
    url.value = '';
    indexPattern.value = '*';
    tier.value = '';
    aliasesText.value = '';
    branch.value = '';
    authType.value = 'none';
    username.value = '';
    password.value = '';
    apiKey.value = '';
    isDefault.value = false;
    production.value = false;
    disabled.value = false;
    verifySsl.value = true;
    align.value = '';
    caCert.value = '';
    proxy.value = '';
    kibanaSpace.value = '';
    kibanaApi.value = '';
    timeoutText.value = '';
    maxSizeText.value = '';
    maskMode.value = 'auto';
    autoIndexMode.value = 'auto';
    columnsText.value = '';
    followKeysText.value = '';
    relatedText.value = 'auto';
    indicesText.value = '';
    fieldsText.value = '';
    serviceMapText.value = '';
    showAdvanced.value = false;
  }
}

watch(
  () => props.payload.env,
  () => {
    resetFromPayload();
  },
  { immediate: true },
);

function clearTestState(): void {
  errorMessage.value = '';
  testSuccess.value = '';
}

function splitCsv(raw: string): string[] {
  return raw
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);
}

function parseJsonMap(raw: string, label: string): Record<string, string> {
  const trimmed = raw.trim();
  if (!trimmed) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    throw new Error(`${label}必须是合法 JSON 对象`);
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error(`${label}必须是 JSON 对象（例如 {"key":"value"}）`);
  }
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(parsed)) {
    if (typeof v !== 'string' || !k.trim() || !v.trim()) {
      throw new Error(`${label}的键值均须为非空字符串`);
    }
    out[k.trim()] = v.trim();
  }
  return out;
}

function buildPayload(): ElkEnvSaveRequest {
  const cleanName = name.value.trim();
  if (!cleanName || !ENV_NAME_RE.test(cleanName)) {
    throw new Error('环境名称须以字母或数字开头，仅允许字母、数字、- 和 _（1-64 位）');
  }
  const cleanUrl = url.value.trim();
  if (!cleanUrl) {
    throw new Error('请填写 ELK / Kibana 地址');
  }
  if (lacksProdPerm.value) {
    throw new Error('当前账号缺少生产环境（prod）权限，无法配置生产环境');
  }
  if (authType.value === 'basic' && !username.value.trim()) {
    throw new Error('Basic 认证须填写用户名');
  }
  const hasExistingApiKey = isEdit.value && envItem.value?.auth_type === 'apikey' && envItem.value?.has_secret;
  if (authType.value === 'apikey' && !apiKey.value.trim() && (!hasExistingApiKey || clearSecret.value)) {
    throw new Error('ApiKey 认证须填写 API Key');
  }

  let timeout: number | null = null;
  if (timeoutText.value.trim()) {
    const t = Number(timeoutText.value.trim());
    if (!Number.isInteger(t) || t < 1 || t > 300) {
      throw new Error('超时秒数须为 1–300 之间的整数');
    }
    timeout = t;
  }

  let maxSize: number | null = null;
  if (maxSizeText.value.trim()) {
    const m = Number(maxSizeText.value.trim());
    if (!Number.isInteger(m) || m < 1 || m > 10000) {
      throw new Error('最大返回条数须为 1–10000 之间的整数');
    }
    maxSize = m;
  }

  const relRaw = relatedText.value.trim();
  let related: 'auto' | 'off' | Record<string, string> = 'auto';
  if (!relRaw || relRaw.toLowerCase() === 'auto') {
    related = 'auto';
  } else if (relRaw.toLowerCase() === 'off') {
    related = 'off';
  } else {
    related = parseJsonMap(relRaw, '关联索引 (related)');
  }

  const req: ElkEnvSaveRequest = {
    name: cleanName,
    mode: mode.value,
    url: cleanUrl,
    index: indexPattern.value.trim() || '*',
    tier: tier.value.trim(),
    aliases: splitCsv(aliasesText.value),
    branch: branch.value.trim(),
    align: align.value.trim(),
    production: effectiveProd.value,
    disabled: disabled.value,
    is_default: isDefault.value,
    auth_type: authType.value,
    verify_ssl: verifySsl.value,
    ca_cert: caCert.value.trim(),
    proxy: proxy.value.trim(),
    kibana_space: mode.value === 'kibana' ? kibanaSpace.value.trim() : '',
    kibana_api: mode.value === 'kibana' ? kibanaApi.value.trim() : '',
    timeout,
    max_size: maxSize,
    mask: maskMode.value === 'auto' ? null : maskMode.value === 'true',
    auto_index: autoIndexMode.value === 'auto' ? null : autoIndexMode.value === 'true',
    columns: splitCsv(columnsText.value),
    follow_keys: splitCsv(followKeysText.value),
    related,
    indices: parseJsonMap(indicesText.value, '索引别名 (indices)'),
    fields: parseJsonMap(fieldsText.value, '字段映射 (fields)'),
    service_map: parseJsonMap(serviceMapText.value, '服务映射 (service_map)'),
  };

  if (authType.value === 'basic') {
    req.username = username.value.trim();
    if (password.value) req.password = password.value;
    if (clearSecret.value) req.clear_secret = true;
  } else if (authType.value === 'apikey') {
    if (apiKey.value.trim()) req.api_key = apiKey.value.trim();
    if (clearSecret.value) req.clear_secret = true;
  }

  return req;
}

async function handleTest(): Promise<void> {
  if (busy.value || testing.value) return;
  errorMessage.value = '';
  testSuccess.value = '';

  let body: ElkEnvSaveRequest;
  try {
    body = buildPayload();
  } catch (e) {
    errorMessage.value = e instanceof Error ? e.message : String(e);
    return;
  }

  testing.value = true;
  try {
    const res = await testElkEnv(body);
    testSuccess.value = `连接成功 (${res.ms}ms)：${res.detail}`;
  } catch (e) {
    errorMessage.value = formatApiError(e, '连通性测试失败');
  } finally {
    testing.value = false;
  }
}

async function handleSubmit(): Promise<void> {
  if (!writable.value || busy.value || testing.value) return;
  errorMessage.value = '';
  testSuccess.value = '';

  let body: ElkEnvSaveRequest;
  try {
    body = buildPayload();
  } catch (e) {
    errorMessage.value = e instanceof Error ? e.message : String(e);
    return;
  }

  busy.value = true;
  try {
    if (isEdit.value && envItem.value) {
      await updateElkEnv(envItem.value.name, body);
      showToast(`已保存 ELK 环境 ${envItem.value.name} 并热生效`);
    } else {
      await createElkEnv(body);
      showToast(`已新增 ELK 环境 ${body.name} 并热生效`);
    }
    props.payload.onSaved?.();
    emit('close');
  } catch (e) {
    errorMessage.value = formatApiError(e, isEdit.value ? '保存环境配置失败' : '新增环境配置失败');
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <SlideDrawer
    embedded
    :title="isEdit ? `编辑 ELK 环境 · ${envItem?.name}` : '新增 ELK 环境'"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <NoticeBanner v-if="!writable" tone="warn">
      <span>{{ writeHint || '当前 ELK 配置来源为只读模式，禁止修改。' }}</span>
    </NoticeBanner>

    <NoticeBanner v-if="lacksProdPerm" tone="error">
      <span>当前账号缺少生产环境（prod）权限，无法新增或修改生产环境配置。</span>
    </NoticeBanner>

    <div ref="anchorRef" />

    <NoticeBanner v-if="errorMessage" tone="error">
      <span>{{ errorMessage }}</span>
    </NoticeBanner>

    <NoticeBanner v-if="testSuccess" tone="success">
      <span>{{ testSuccess }}</span>
    </NoticeBanner>

    <form
      id="elk-env-form"
      class="stack"
      @submit.prevent="handleSubmit"
      @input="clearTestState"
    >
      <div class="grid-2">
        <div class="field">
          <label class="field-label" for="elk-env-name">环境名称</label>
          <input
            id="elk-env-name"
            v-model="name"
            type="text"
            class="mono"
            required
            maxlength="64"
            placeholder="例如 test、uat、prod"
            :disabled="isEdit || busy"
          />
          <span class="field-hint">
            {{ isEdit ? '环境名不可修改' : '仅允许字母、数字、- 和 _，且须字母/数字开头' }}
          </span>
        </div>

        <div class="field">
          <label class="field-label" for="elk-env-mode">访问模式</label>
          <select id="elk-env-mode" v-model="mode" :disabled="busy" @change="clearTestState">
            <option value="kibana">kibana（Kibana 代理）</option>
            <option value="es">es（Elasticsearch 直连）</option>
          </select>
        </div>
      </div>

      <div class="field">
        <label class="field-label" for="elk-env-url">服务地址</label>
        <input
          id="elk-env-url"
          v-model="url"
          type="url"
          class="mono"
          required
          placeholder="https://kibana-test.example.com"
          :disabled="busy"
        />
      </div>

      <div class="grid-2">
        <div class="field">
          <label class="field-label" for="elk-env-index">默认索引模式</label>
          <input
            id="elk-env-index"
            v-model="indexPattern"
            type="text"
            class="mono"
            placeholder="app-test-* 或 *"
            :disabled="busy"
          />
        </div>

        <div class="field">
          <label class="field-label" for="elk-env-tier">环境级别</label>
          <select id="elk-env-tier" v-model="tier" :disabled="busy" @change="clearTestState">
            <option value="">按环境名自动推断</option>
            <option value="dev">dev（开发）</option>
            <option value="test">test（测试）</option>
            <option value="staging">staging（预发）</option>
            <option value="prod">prod（生产）</option>
          </select>
        </div>
      </div>

      <div class="grid-2">
        <div class="field">
          <label class="field-label" for="elk-env-aliases">环境别名（可选）</label>
          <input
            id="elk-env-aliases"
            v-model="aliasesText"
            type="text"
            placeholder="测试, qa"
            :disabled="busy"
          />
          <span class="field-hint">多个别名用逗号分隔</span>
        </div>

        <div class="field">
          <label class="field-label" for="elk-env-branch">默认代码分支（可选）</label>
          <input
            id="elk-env-branch"
            v-model="branch"
            type="text"
            class="mono"
            placeholder="留空按级别预设（如 beta）"
            :disabled="busy"
          />
        </div>
      </div>

      <!-- Authentication Section -->
      <div class="stack-sm pt-2 border-t">
        <div class="field">
          <label class="field-label" for="elk-env-auth">认证方式</label>
          <select id="elk-env-auth" v-model="authType" :disabled="busy" @change="clearTestState">
            <option value="none">无认证 (none)</option>
            <option value="basic">用户名 / 密码 (Basic)</option>
            <option value="apikey">API Key (ApiKey)</option>
          </select>
        </div>

        <template v-if="authType === 'basic'">
          <div class="grid-2">
            <div class="field">
              <label class="field-label" for="elk-env-user">用户名</label>
              <input
                id="elk-env-user"
                v-model="username"
                type="text"
                class="mono"
                required
                placeholder="log_reader"
                :disabled="busy"
              />
            </div>

            <div class="field">
              <label class="field-label" for="elk-env-pass">密码</label>
              <input
                id="elk-env-pass"
                v-model="password"
                type="password"
                class="mono"
                autocomplete="new-password"
                :placeholder="
                  isEdit && envItem?.has_secret && envItem?.auth_type === 'basic'
                    ? '留空沿用已有密码'
                    : '明文、env:VAR 或 keychain:...'
                "
                :disabled="busy || clearSecret"
              />
            </div>
          </div>
          <label
            v-if="isEdit && envItem?.has_secret && envItem?.auth_type === 'basic'"
            class="check-label text-xs muted"
          >
            <input v-model="clearSecret" type="checkbox" :disabled="busy" />
            <span>清空当前已保存密码</span>
          </label>
        </template>

        <template v-else-if="authType === 'apikey'">
          <div class="field">
            <label class="field-label" for="elk-env-apikey">API Key</label>
            <input
              id="elk-env-apikey"
              v-model="apiKey"
              type="password"
              class="mono"
              autocomplete="new-password"
              :placeholder="
                isEdit && envItem?.has_secret && envItem?.auth_type === 'apikey'
                  ? '留空沿用已有 API Key'
                  : 'Base64 Key、env:VAR 或 keychain:...'
              "
              :disabled="busy"
            />
          </div>
        </template>
      </div>

      <!-- Flags -->
      <div class="panel">
        <label class="panel-list-item clickable">
          <div class="stack-xs">
            <strong>设为默认查询环境</strong>
            <span class="muted text-sm">工具调用未指定 env 时默认使用该环境（生产环境受保护限制）</span>
          </div>
          <input v-model="isDefault" type="checkbox" :disabled="busy" />
        </label>

        <label
          class="panel-list-item"
          :class="{ clickable: !isTierForcedProd, 'opacity-70': isTierForcedProd }"
        >
          <div class="stack-xs">
            <strong>生产环境保护 (production)</strong>
            <span class="muted text-sm">
              {{
                isTierForcedProd
                  ? '当前级别或名称判定为生产环境，已强制开启生产保护（禁止自动探活与隐式查询）'
                  : '开启后自动脱敏并禁止自动探活，需显式确认方可查询'
              }}
            </span>
          </div>
          <input
            :checked="effectiveProd"
            type="checkbox"
            :disabled="busy || isTierForcedProd"
            @change="production = ($event.target as HTMLInputElement).checked"
          />
        </label>

        <label class="panel-list-item clickable">
          <div class="stack-xs">
            <strong class="text-error">禁用此环境 (disabled)</strong>
            <span class="muted text-sm">禁用后不再参与后台探活，MCP 工具与工作台查询将拒绝使用此环境</span>
          </div>
          <input v-model="disabled" type="checkbox" :disabled="busy" />
        </label>
      </div>

      <!-- Collapsible Advanced Settings -->
      <div class="stack-sm pt-2 border-t">
        <div class="row">
          <button
            type="button"
            class="btn btn-sm"
            @click="showAdvanced = !showAdvanced"
          >
            {{ showAdvanced ? '收起高级配置 ▲' : '展开高级配置 ▼' }}
          </button>
          <span class="subtle text-xs">TLS、Kibana Space、超时、字段与服务映射等</span>
        </div>

        <div v-if="showAdvanced" class="stack pt-2">
          <label class="check-label">
            <input v-model="verifySsl" type="checkbox" :disabled="busy" />
            <span>校验 HTTPS 服务端证书 (verify_ssl)</span>
          </label>

          <div v-if="mode === 'kibana'" class="grid-2">
            <div class="field">
              <label class="field-label" for="elk-env-space">Kibana Space</label>
              <input
                id="elk-env-space"
                v-model="kibanaSpace"
                type="text"
                class="mono"
                placeholder="default 留空"
                :disabled="busy"
              />
            </div>
            <div class="field">
              <label class="field-label" for="elk-env-kapi">Kibana API 模式</label>
              <input
                id="elk-env-kapi"
                v-model="kibanaApi"
                type="text"
                class="mono"
                placeholder="自动探测留空"
                :disabled="busy"
              />
            </div>
          </div>

          <div class="grid-2">
            <div class="field">
              <label class="field-label" for="elk-env-ca">CA 证书路径</label>
              <input
                id="elk-env-ca"
                v-model="caCert"
                type="text"
                class="mono"
                placeholder="/config/ca.crt"
                :disabled="busy"
              />
            </div>
            <div class="field">
              <label class="field-label" for="elk-env-proxy">HTTP 代理</label>
              <input
                id="elk-env-proxy"
                v-model="proxy"
                type="text"
                class="mono"
                placeholder="http://proxy:8080"
                :disabled="busy"
              />
            </div>
          </div>

          <div class="grid-2">
            <div class="field">
              <label class="field-label" for="elk-env-timeout">请求超时（秒）</label>
              <input
                id="elk-env-timeout"
                v-model="timeoutText"
                type="number"
                min="1"
                max="300"
                class="mono num"
                placeholder="默认 60"
                :disabled="busy"
              />
            </div>
            <div class="field">
              <label class="field-label" for="elk-env-maxsize">单次最大条数</label>
              <input
                id="elk-env-maxsize"
                v-model="maxSizeText"
                type="number"
                min="1"
                max="10000"
                class="mono num"
                placeholder="默认 500"
                :disabled="busy"
              />
            </div>
          </div>

          <div class="grid-3">
            <div class="field">
              <label class="field-label" for="elk-env-align">分支对齐</label>
              <select id="elk-env-align" v-model="align" :disabled="busy">
                <option value="">按级别预设</option>
                <option value="deploy">deploy</option>
                <option value="head">head</option>
              </select>
            </div>
            <div class="field">
              <label class="field-label" for="elk-env-mask">日志脱敏</label>
              <select id="elk-env-mask" v-model="maskMode" :disabled="busy">
                <option value="auto">默认（仅生产脱敏）</option>
                <option value="true">强制开启</option>
                <option value="false">关闭</option>
              </select>
            </div>
            <div class="field">
              <label class="field-label" for="elk-env-autoindex">自动构建索引</label>
              <select id="elk-env-autoindex" v-model="autoIndexMode" :disabled="busy">
                <option value="auto">默认</option>
                <option value="true">开启</option>
                <option value="false">关闭</option>
              </select>
            </div>
          </div>

          <div class="grid-2">
            <div class="field">
              <label class="field-label" for="elk-env-cols">默认展示列（逗号分隔）</label>
              <input
                id="elk-env-cols"
                v-model="columnsText"
                type="text"
                class="mono"
                placeholder="time.keyword, level, host.name, traceId, message"
                :disabled="busy"
              />
            </div>
            <div class="field">
              <label class="field-label" for="elk-env-follow">追踪键（逗号分隔）</label>
              <input
                id="elk-env-follow"
                v-model="followKeysText"
                type="text"
                class="mono"
                placeholder="detectId, orderId, requestId"
                :disabled="busy"
              />
            </div>
          </div>

          <div class="field">
            <label class="field-label" for="elk-env-related">关联索引 (related)</label>
            <input
              id="elk-env-related"
              v-model="relatedText"
              type="text"
              class="mono"
              placeholder='auto、off 或 {"algo":"beta-algo-*"}'
              :disabled="busy"
            />
            <span v-if="relatedJsonError" class="field-hint text-error">{{ relatedJsonError }}</span>
          </div>

          <div class="field">
            <label class="field-label" for="elk-env-indices">命名索引别名 (JSON 对象)</label>
            <textarea
              id="elk-env-indices"
              v-model="indicesText"
              rows="2"
              class="mono"
              placeholder='{"algo": "beta-algo-*"}'
              :disabled="busy"
            />
            <span v-if="indicesJsonError" class="field-hint text-error">{{ indicesJsonError }}</span>
          </div>

          <div class="field">
            <label class="field-label" for="elk-env-fields">字段映射覆盖 (JSON 对象)</label>
            <textarea
              id="elk-env-fields"
              v-model="fieldsText"
              rows="2"
              class="mono"
              placeholder='{"service": "kubernetes.labels.app"}'
              :disabled="busy"
            />
            <span v-if="fieldsJsonError" class="field-hint text-error">{{ fieldsJsonError }}</span>
          </div>

          <div class="field">
            <label class="field-label" for="elk-env-smap">服务→仓库映射 (JSON 对象)</label>
            <textarea
              id="elk-env-smap"
              v-model="serviceMapText"
              rows="2"
              class="mono"
              placeholder='{"order-api": "backend/order-service"}'
              :disabled="busy"
            />
            <span v-if="serviceMapJsonError" class="field-hint text-error">{{ serviceMapJsonError }}</span>
          </div>
        </div>
      </div>
    </form>

    <template #footer>
      <button
        type="button"
        class="btn mr-auto"
        :disabled="busy || testing || !writeEnabled || lacksProdPerm"
        @click="handleTest"
      >
        {{ testing ? '测试中…' : '测试连接' }}
      </button>
      <button type="button" class="btn" :disabled="busy || testing" @click="emit('close')">
        取消
      </button>
      <button
        type="submit"
        form="elk-env-form"
        class="btn btn-primary"
        :disabled="busy || testing || !writable || lacksProdPerm"
      >
        {{ busy ? '保存中…' : isEdit ? '保存环境' : '新增环境' }}
      </button>
    </template>
  </SlideDrawer>
</template>
