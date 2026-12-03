/**
 * Shared UI state, navigation, drawer registry, modal, and primitive component contracts.
 */

import type { CallItem, ElkEnvConfigItem, GitLabSourceItem, TokenMember, TokenSnippet } from './api';

export type ThemeMode = 'light' | 'dark';

export type NavPage = 'overview' | 'workbench' | 'storage' | 'audit' | 'system';

export type WorkbenchMode = 'search' | 'trace' | 'locate' | 'adv';
export type WorkbenchAdvTab = 'agg' | 'indices' | 'dsl' | 'services';
export type StorageTab = 'worktrees' | 'repos';
export type AuditTab = 'calls' | 'changes' | 'oplogs';
export type SystemTab = 'members' | 'envs' | 'doctor' | 'gitlab';

export type StatusTone = 'default' | 'success' | 'warning' | 'error' | 'info' | 'muted';

export type IconName =
  | 'overview'
  | 'workbench'
  | 'storage'
  | 'audit'
  | 'members'
  | 'sun'
  | 'moon'
  | 'search'
  | 'sliders'
  | 'refresh'
  | 'trash'
  | 'plus'
  | 'copy'
  | 'key'
  | 'sidebar'
  | 'expand'
  | 'compress'
  | 'activity'
  | 'clock'
  | 'shield'
  | 'zap'
  | 'help';

export interface SegmentedOption<T extends string = string> {
  value: T;
  label: string;
  badge?: string | number;
}

export interface LineTabItem<T extends string = string> {
  value: T;
  label: string;
  badge?: string | number;
  badgeTone?: StatusTone;
}

export interface KeyValueItem {
  label: string;
  value: string;
  mono?: boolean;
  num?: boolean;
}

export type ChartTone =
  | 'chart-1'
  | 'chart-2'
  | 'chart-3'
  | 'chart-4'
  | 'chart-5'
  | 'success'
  | 'warning'
  | 'error'
  | 'info'
  | 'muted';

export interface StackedBarSegment {
  key: string;
  label: string;
  value: number;
  tone: ChartTone;
}

export interface TrendChartPoint {
  bucket: string;
  total: number;
  ok: number;
  fail: number;
  avgMs: number;
}

export interface DonutSegment {
  key: string;
  label: string;
  value: number;
  tone: ChartTone;
}

export interface MetricBarItem {
  key: string;
  label: string;
  subLabel?: string;
  value: number;
  valueText: string;
  badge?: string;
  badgeTone?: StatusTone;
  tone?: ChartTone;
  failCount?: number;
  clickable?: boolean;
}

/* Typed Drawer Registry Payloads */
export interface DrawerPayloadMap {
  tasks: Record<string, never>;
  'task-detail': {
    taskId: string;
  };
  gc: {
    branchDays?: number;
    exactDays?: number;
    onCompleted?: () => void;
  };
  'call-detail': {
    callId: string;
    call?: CallItem;
  };
  'member-form': {
    member?: TokenMember | null;
    onSaved?: () => void;
  };
  'member-token': {
    onSaved?: () => void;
    member: TokenMember;
    onEdit?: (member: TokenMember) => void;
    onRotate?: (member: TokenMember, snippetOnly: boolean) => void;
  };
  'gitlab-source': {
    source?: GitLabSourceItem | null;
    onSaved?: (msg: string) => void;
  };
  'env-form': {
    env?: ElkEnvConfigItem | null;
    onSaved?: () => void;
  };
  'token-reveal': {
    name: string;
    applied: boolean;
    token: string;
    code: boolean;
    prod: boolean;
    admin?: boolean;
    clients?: Record<string, string>;
    snippet?: TokenSnippet;
  };
  'change-password': Record<string, never>;
  'quick-guide': Record<string, never>;
  clone: {
    onSubmitted?: () => void;
  };
  prepare: {
    repo?: string;
    branch?: string;
    commit?: string;
    env?: string;
    onSubmitted?: () => void;
  };
}

export type DrawerType = keyof DrawerPayloadMap;

export type DrawerEntry = {
  [K in DrawerType]: {
    type: K;
    data: DrawerPayloadMap[K];
  };
}[DrawerType];

/* Confirmation Modal Options */
export interface ConfirmOptions {
  title: string;
  desc: string;
  confirmText?: string;
  cancelText?: string;
  danger?: boolean;
  note?: string;
}

/* Toast Notification */
export interface ToastState {
  visible: boolean;
  message: string;
  tone: 'default' | 'error';
}

/* Cross-page Workbench Handoff */
export interface WorkbenchTraceHandoff {
  traceId: string;
  env?: string;
  windowSince?: string;
  windowUntil?: string;
  windowEstimated?: boolean;
  fromAudit?: boolean;
}

export interface WorkbenchLocateHandoff {
  env?: string;
  host?: string;
  repo?: string;
  stack?: string;
  fromAudit?: boolean;
}

/* Sidebar / Topbar shared live metadata updated by views */
export interface ShellLiveMeta {
  overviewOk: boolean | null;
  serverSubtitle: string;
  storageDiskLabel: string;
  doctorWarnCount: number;
  gitnexusEnabled: boolean;
  gitnexusOnline: boolean;
  gitnexusPort: number | null;
  pendingDoctorRun: boolean;
}
