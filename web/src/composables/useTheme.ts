import { readonly, ref } from 'vue';
import type { ThemeMode } from '@/types/ui';

const THEME_STORAGE_KEY = 'elk_admin_theme';

function loadInitialTheme(): ThemeMode {
  try {
    const saved = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (saved === 'dark' || saved === 'light') {
      return saved;
    }
  } catch {
    // localStorage unavailable
  }
  if (
    typeof window !== 'undefined' &&
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-color-scheme: dark)').matches
  ) {
    return 'dark';
  }
  return 'light';
}

const theme = ref<ThemeMode>(loadInitialTheme());

function applyThemeToDom(mode: ThemeMode): void {
  if (typeof document !== 'undefined') {
    document.documentElement.setAttribute('data-theme', mode);
  }
}

applyThemeToDom(theme.value);

export function useTheme() {
  function setTheme(mode: ThemeMode): void {
    theme.value = mode;
    applyThemeToDom(mode);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, mode);
    } catch {
      // localStorage unavailable
    }
  }

  function toggleTheme(): void {
    setTheme(theme.value === 'dark' ? 'light' : 'dark');
  }

  return {
    theme: readonly(theme),
    setTheme,
    toggleTheme,
  };
}
