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

function parseHashPage(hash: string): NavPage {
  const clean = hash.replace(/^#\/?/, '').split('?')[0].split('/')[0].trim().toLowerCase();
  if (clean === 'members') return 'system';
  if ((VALID_PAGES as string[]).includes(clean)) {
    return clean as NavPage;
  }
  return 'overview';
}

const currentPage = ref<NavPage>(
  typeof window !== 'undefined' ? parseHashPage(window.location.hash) : 'overview',
);

const workbenchMode = ref<WorkbenchMode>('search');
const workbenchAdvTab = ref<WorkbenchAdvTab>('agg');
const storageTab = ref<StorageTab>('worktrees');
const auditTab = ref<AuditTab>('calls');
const systemTab = ref<SystemTab>('members');
const selectedOpLog = ref<string>('sync.log');

const fromAudit = ref(false);
const traceHandoff = ref<WorkbenchTraceHandoff | null>(null);
const locateHandoff = ref<WorkbenchLocateHandoff | null>(null);
const tokenReveal = ref<DrawerPayloadMap['token-reveal'] | null>(null);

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

function syncHashFromWindow(): void {
  if (typeof window === 'undefined') return;
  currentPage.value = parseHashPage(window.location.hash);
}

export function useNav() {
  const drawer = useDrawer();

  if (!hashListenerBound && typeof window !== 'undefined') {
    hashListenerBound = true;
    window.addEventListener('hashchange', syncHashFromWindow);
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

    currentPage.value = page;
    if (typeof window !== 'undefined') {
      const nextHash = `#${page}`;
      if (window.location.hash !== nextHash) {
        window.location.hash = nextHash;
      }
      window.scrollTo({ top: 0, behavior: 'auto' });
    }
  }

  function setWorkbenchMode(mode: WorkbenchMode): void {
    workbenchMode.value = mode;
  }

  function setWorkbenchAdvTab(tab: WorkbenchAdvTab): void {
    workbenchAdvTab.value = tab;
  }

  function setStorageTab(tab: StorageTab): void {
    storageTab.value = tab;
  }

  function setAuditTab(tab: AuditTab): void {
    auditTab.value = tab;
  }

  function setSystemTab(tab: SystemTab): void {
    if (tab !== 'members') {
      tokenReveal.value = null;
    }
    systemTab.value = tab;
  }

  function openTokenReveal(payload: DrawerPayloadMap['token-reveal']): void {
    drawer.close();
    tokenReveal.value = payload;
    systemTab.value = 'members';
    currentPage.value = 'system';
    if (typeof window !== 'undefined') {
      if (window.location.hash !== '#system') {
        window.location.hash = '#system';
      }
      window.scrollTo({ top: 0, behavior: 'auto' });
    }
  }

  function closeTokenReveal(): void {
    tokenReveal.value = null;
  }

  function setSelectedOpLog(fileName: string): void {
    selectedOpLog.value = fileName;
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
