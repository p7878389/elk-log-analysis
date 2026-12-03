import { reactive, readonly, ref } from 'vue';
import type {
  AuditTab,
  DrawerPayloadMap,
  NavPage,
  ShellLiveMeta,
  StorageTab,
  SystemTab,
  WorkbenchAdvTab,
  WorkbenchLocateHandoff,
  WorkbenchMode,
  WorkbenchTraceHandoff,
} from '@/types/ui';
import { useDrawer } from './useDrawer';

const VALID_PAGES: NavPage[] = ['overview', 'workbench', 'storage', 'audit', 'system'];
const VALID_WORKBENCH_MODES: WorkbenchMode[] = ['search', 'trace', 'locate', 'adv'];
const VALID_WORKBENCH_ADV_TABS: WorkbenchAdvTab[] = ['agg', 'indices', 'dsl', 'services'];
const VALID_STORAGE_TABS: StorageTab[] = ['worktrees', 'repos'];
const VALID_AUDIT_TABS: AuditTab[] = ['calls', 'changes', 'oplogs'];
const VALID_SYSTEM_TABS: SystemTab[] = ['members', 'envs', 'gitlab', 'doctor'];

function parseHashState(hash: string): {
  page: NavPage;
  params: URLSearchParams;
} {
  const stripped = hash.replace(/^#\/?/, '');
  const qIdx = stripped.indexOf('?');
  const pagePart = (qIdx >= 0 ? stripped.slice(0, qIdx) : stripped)
    .split('/')[0]
    .trim()
    .toLowerCase();
  const params = new URLSearchParams(qIdx >= 0 ? stripped.slice(qIdx + 1) : '');
  const page: NavPage =
    pagePart === 'members'
      ? 'system'
      : (VALID_PAGES as string[]).includes(pagePart)
        ? (pagePart as NavPage)
        : 'overview';
  return { page, params };
}

function pickValid<T extends string>(raw: string | null, allowed: readonly T[]): T | null {
  if (!raw) return null;
  const trimmed = raw.trim() as T;
  return allowed.includes(trimmed) ? trimmed : null;
}

const initialHash = typeof window !== 'undefined' ? parseHashState(window.location.hash) : null;

const currentPage = ref<NavPage>(initialHash?.page ?? 'overview');

const workbenchMode = ref<WorkbenchMode>(
  (initialHash?.page === 'workbench' &&
    pickValid(initialHash.params.get('mode'), VALID_WORKBENCH_MODES)) ||
    'search',
);
const workbenchAdvTab = ref<WorkbenchAdvTab>(
  (initialHash?.page === 'workbench' &&
    pickValid(initialHash.params.get('adv'), VALID_WORKBENCH_ADV_TABS)) ||
    'agg',
);
const storageTab = ref<StorageTab>(
  (initialHash?.page === 'storage' &&
    pickValid(initialHash.params.get('tab'), VALID_STORAGE_TABS)) ||
    'worktrees',
);
const auditTab = ref<AuditTab>(
  (initialHash?.page === 'audit' &&
    pickValid(initialHash.params.get('tab'), VALID_AUDIT_TABS)) ||
    'calls',
);
const systemTab = ref<SystemTab>(
  (initialHash?.page === 'system' &&
    pickValid(initialHash.params.get('tab'), VALID_SYSTEM_TABS)) ||
    'members',
);
const selectedOpLog = ref<string>(
  (initialHash?.page === 'audit' && initialHash.params.get('file')?.trim()) || 'sync.log',
);

const fromAudit = ref(false);
const traceHandoff = ref<WorkbenchTraceHandoff | null>(null);
const locateHandoff = ref<WorkbenchLocateHandoff | null>(null);
const tokenReveal = ref<DrawerPayloadMap['token-reveal'] | null>(null);
const bigScreenMode = ref(false);

const shellMeta = reactive<ShellLiveMeta>({
  overviewOk: null,
  serverSubtitle: '',
  storageDiskLabel: '',
  doctorWarnCount: 0,
  gitnexusEnabled: false,
  gitnexusOnline: false,
  gitnexusPort: null,
  pendingDoctorRun: false,
});

let hashListenerBound = false;
let fullscreenListenerBound = false;

function setBigScreenMode(v: boolean): void {
  bigScreenMode.value = v;
  if (typeof document === 'undefined') return;
  if (v) {
    document.documentElement.requestFullscreen?.().catch(() => {});
  } else if (document.fullscreenElement) {
    document.exitFullscreen?.().catch(() => {});
  }
}

function toggleBigScreen(): void {
  setBigScreenMode(!bigScreenMode.value);
}

function handleFullscreenChange(): void {
  if (typeof document === 'undefined') return;
  if (!document.fullscreenElement && bigScreenMode.value) {
    bigScreenMode.value = false;
  }
}

function buildCurrentHash(): string {
  const page = currentPage.value;
  const params = new URLSearchParams();
  if (page === 'workbench') {
    if (workbenchMode.value !== 'search') {
      params.set('mode', workbenchMode.value);
    }
    if (workbenchMode.value === 'adv' && workbenchAdvTab.value !== 'agg') {
      params.set('adv', workbenchAdvTab.value);
    }
  } else if (page === 'storage') {
    if (storageTab.value !== 'worktrees') {
      params.set('tab', storageTab.value);
    }
  } else if (page === 'audit') {
    if (auditTab.value !== 'calls') {
      params.set('tab', auditTab.value);
    }
    if (auditTab.value === 'oplogs' && selectedOpLog.value && selectedOpLog.value !== 'sync.log') {
      params.set('file', selectedOpLog.value);
    }
  } else if (page === 'system') {
    if (systemTab.value !== 'members') {
      params.set('tab', systemTab.value);
    }
  }
  const qs = params.toString();
  return qs ? `#${page}?${qs}` : `#${page}`;
}

function replaceWindowHash(): void {
  if (typeof window === 'undefined') return;
  const nextHash = buildCurrentHash();
  if (window.location.hash !== nextHash) {
    window.history.replaceState(null, '', nextHash);
  }
}

function syncHashFromWindow(): void {
  if (typeof window === 'undefined') return;
  const parsed = parseHashState(window.location.hash);
  currentPage.value = parsed.page;
  if (parsed.page === 'workbench') {
    workbenchMode.value = pickValid(parsed.params.get('mode'), VALID_WORKBENCH_MODES) ?? 'search';
    workbenchAdvTab.value = pickValid(parsed.params.get('adv'), VALID_WORKBENCH_ADV_TABS) ?? 'agg';
  } else if (parsed.page === 'storage') {
    storageTab.value = pickValid(parsed.params.get('tab'), VALID_STORAGE_TABS) ?? 'worktrees';
  } else if (parsed.page === 'audit') {
    auditTab.value = pickValid(parsed.params.get('tab'), VALID_AUDIT_TABS) ?? 'calls';
    const fileParam = parsed.params.get('file')?.trim();
    if (fileParam) selectedOpLog.value = fileParam;
  } else if (parsed.page === 'system') {
    systemTab.value = pickValid(parsed.params.get('tab'), VALID_SYSTEM_TABS) ?? 'members';
    if (systemTab.value !== 'members') {
      tokenReveal.value = null;
    }
  }
  if (parsed.page !== 'overview' && bigScreenMode.value) {
    setBigScreenMode(false);
  }
}

export function useNav() {
  const drawer = useDrawer();

  if (!hashListenerBound && typeof window !== 'undefined') {
    hashListenerBound = true;
    window.addEventListener('hashchange', syncHashFromWindow);
  }
  if (!fullscreenListenerBound && typeof document !== 'undefined') {
    fullscreenListenerBound = true;
    document.addEventListener('fullscreenchange', handleFullscreenChange);
  }

  function navigate(
    page: NavPage,
    opts?: {
      workbenchMode?: WorkbenchMode;
      storageTab?: StorageTab;
      auditTab?: AuditTab;
      systemTab?: SystemTab;
    },
  ): void {
    if (opts?.workbenchMode) workbenchMode.value = opts.workbenchMode;
    if (opts?.storageTab) storageTab.value = opts.storageTab;
    if (opts?.auditTab) auditTab.value = opts.auditTab;
    if (opts?.systemTab) systemTab.value = opts.systemTab;

    if (page !== 'system' || (opts?.systemTab && opts.systemTab !== 'members')) {
      tokenReveal.value = null;
    }

    if (page !== 'overview' && bigScreenMode.value) {
      setBigScreenMode(false);
    }

    currentPage.value = page;
    if (typeof window !== 'undefined') {
      const nextHash = buildCurrentHash();
      if (window.location.hash !== nextHash) {
        window.location.hash = nextHash;
      }
      window.scrollTo({ top: 0, behavior: 'auto' });
    }
  }

  function setWorkbenchMode(mode: WorkbenchMode): void {
    workbenchMode.value = mode;
    if (currentPage.value === 'workbench') replaceWindowHash();
  }

  function setWorkbenchAdvTab(tab: WorkbenchAdvTab): void {
    workbenchAdvTab.value = tab;
    if (currentPage.value === 'workbench') replaceWindowHash();
  }

  function setStorageTab(tab: StorageTab): void {
    storageTab.value = tab;
    if (currentPage.value === 'storage') replaceWindowHash();
  }

  function setAuditTab(tab: AuditTab): void {
    auditTab.value = tab;
    if (currentPage.value === 'audit') replaceWindowHash();
  }

  function setSystemTab(tab: SystemTab): void {
    if (tab !== 'members') {
      tokenReveal.value = null;
    }
    systemTab.value = tab;
    if (currentPage.value === 'system') replaceWindowHash();
  }

  function openTokenReveal(payload: DrawerPayloadMap['token-reveal']): void {
    drawer.close();
    tokenReveal.value = payload;
    systemTab.value = 'members';
    currentPage.value = 'system';
    if (typeof window !== 'undefined') {
      const nextHash = buildCurrentHash();
      if (window.location.hash !== nextHash) {
        window.location.hash = nextHash;
      }
      window.scrollTo({ top: 0, behavior: 'auto' });
    }
  }

  function closeTokenReveal(): void {
    tokenReveal.value = null;
  }

  function setSelectedOpLog(fileName: string): void {
    selectedOpLog.value = fileName;
    if (currentPage.value === 'audit' && auditTab.value === 'oplogs') {
      replaceWindowHash();
    }
  }

  function openOpLog(fileName: string): void {
    drawer.close();
    selectedOpLog.value = fileName;
    navigate('audit', { auditTab: 'oplogs' });
  }

  function jumpToTrace(handoff: WorkbenchTraceHandoff): void {
    drawer.close();
    traceHandoff.value = { ...handoff };
    fromAudit.value = Boolean(handoff.fromAudit);
    navigate('workbench', { workbenchMode: 'trace' });
  }

  function jumpToLocate(handoff: WorkbenchLocateHandoff): void {
    drawer.close();
    locateHandoff.value = { ...handoff };
    fromAudit.value = Boolean(handoff.fromAudit);
    navigate('workbench', { workbenchMode: 'locate' });
  }

  function clearTraceHandoff(): void {
    traceHandoff.value = null;
  }

  function clearLocateHandoff(): void {
    locateHandoff.value = null;
  }

  function returnToAudit(): void {
    fromAudit.value = false;
    navigate('audit', { auditTab: 'calls' });
  }

  function clearFromAudit(): void {
    fromAudit.value = false;
  }

  function goToDoctorAndRun(): void {
    shellMeta.pendingDoctorRun = true;
    navigate('system', { systemTab: 'doctor' });
  }

  function consumePendingDoctorRun(): boolean {
    if (!shellMeta.pendingDoctorRun) return false;
    shellMeta.pendingDoctorRun = false;
    return true;
  }

  function updateShellMeta(patch: Partial<ShellLiveMeta>): void {
    Object.assign(shellMeta, patch);
  }

  return {
    currentPage: readonly(currentPage),
    workbenchMode: readonly(workbenchMode),
    workbenchAdvTab: readonly(workbenchAdvTab),
    storageTab: readonly(storageTab),
    auditTab: readonly(auditTab),
    systemTab: readonly(systemTab),
    selectedOpLog: readonly(selectedOpLog),
    fromAudit: readonly(fromAudit),
    traceHandoff: readonly(traceHandoff),
    locateHandoff: readonly(locateHandoff),
    tokenReveal: readonly(tokenReveal),
    shellMeta: readonly(shellMeta),
    bigScreenMode: readonly(bigScreenMode),
    setBigScreenMode,
    toggleBigScreen,
    navigate,
    setWorkbenchMode,
    setWorkbenchAdvTab,
    setStorageTab,
    setAuditTab,
    setSystemTab,
    openTokenReveal,
    closeTokenReveal,
    setSelectedOpLog,
    openOpLog,
    jumpToTrace,
    jumpToLocate,
    clearTraceHandoff,
    clearLocateHandoff,
    returnToAudit,
    clearFromAudit,
    goToDoctorAndRun,
    consumePendingDoctorRun,
    updateShellMeta,
  };
}
