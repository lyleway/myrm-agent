/**
 * [INPUT]
 * - localStorage `theme` preference (light / dark / system)
 * - prefers-color-scheme media query for system mode
 *
 * [OUTPUT]
 * - ThemeProvider: applies the resolved light/dark class and color-scheme to the document root
 * - useTheme: theme, resolvedTheme, systemTheme, setTheme, themes
 *
 * [POS]
 * Lightweight theme runtime for the static SPA; the pre-hydration script in `public/theme-init.js` applies the same
 * class before first paint so the shell never flashes the wrong palette.
 */
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';

export type Theme = 'light' | 'dark' | 'system';
export type ResolvedTheme = 'light' | 'dark';

export interface ThemeContextValue {
  theme: Theme | undefined;
  resolvedTheme: ResolvedTheme | undefined;
  systemTheme: ResolvedTheme | undefined;
  themes: readonly Theme[];
  setTheme: (theme: Theme) => void;
}

const DEFAULT_VALUE: ThemeContextValue = {
  theme: undefined,
  resolvedTheme: undefined,
  systemTheme: undefined,
  themes: [],
  setTheme: () => undefined,
};

const ThemeContext = createContext<ThemeContextValue>(DEFAULT_VALUE);

export interface ThemeProviderProps {
  children: ReactNode;
  defaultTheme?: Theme;
  storageKey?: string;
  enableSystem?: boolean;
}

function prefersDark(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return true;
  }
  return window.matchMedia('(prefers-color-scheme: dark)').matches;
}

function readStoredTheme(storageKey: string, defaultTheme: Theme, enableSystem: boolean): Theme {
  if (typeof window === 'undefined') {
    return defaultTheme;
  }
  try {
    const stored = window.localStorage.getItem(storageKey);
    if (stored === 'light' || stored === 'dark') {
      return stored;
    }
    if (stored === 'system' && enableSystem) {
      return 'system';
    }
  } catch {
    // Storage can be blocked (privacy mode); fall back to the configured default.
  }
  return defaultTheme;
}

function applyResolvedTheme(resolved: ResolvedTheme): void {
  if (typeof document === 'undefined') {
    return;
  }
  const root = document.documentElement;
  root.classList.remove('light', 'dark');
  root.classList.add(resolved);
  root.style.colorScheme = resolved;
}

export function ThemeProvider({
  children,
  defaultTheme = 'dark',
  storageKey = 'theme',
  enableSystem = true,
}: ThemeProviderProps) {
  const [theme, setThemeState] = useState<Theme>(() => readStoredTheme(storageKey, defaultTheme, enableSystem));
  const [systemTheme, setSystemTheme] = useState<ResolvedTheme>(() => (prefersDark() ? 'dark' : 'light'));
  const resolvedTheme: ResolvedTheme = theme === 'system' ? systemTheme : theme;

  useEffect(() => {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return;
    }
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const sync = (): void => setSystemTheme(media.matches ? 'dark' : 'light');
    sync();
    media.addEventListener('change', sync);
    return () => media.removeEventListener('change', sync);
  }, []);

  useEffect(() => {
    applyResolvedTheme(resolvedTheme);
  }, [resolvedTheme]);

  useEffect(() => {
    if (typeof window === 'undefined') {
      return;
    }
    const onStorage = (event: StorageEvent): void => {
      if (event.key !== storageKey) {
        return;
      }
      const next = event.newValue;
      if (next === 'light' || next === 'dark' || (next === 'system' && enableSystem)) {
        setThemeState(next);
      }
    };
    window.addEventListener('storage', onStorage);
    return () => window.removeEventListener('storage', onStorage);
  }, [enableSystem, storageKey]);

  const setTheme = useCallback(
    (next: Theme): void => {
      const normalized: Theme = next === 'system' && !enableSystem ? defaultTheme : next;
      setThemeState(normalized);
      try {
        window.localStorage.setItem(storageKey, normalized);
      } catch {
        // Storage can be blocked; the in-memory theme still applies.
      }
    },
    [defaultTheme, enableSystem, storageKey],
  );

  const value = useMemo<ThemeContextValue>(
    () => ({
      theme,
      resolvedTheme,
      systemTheme,
      themes: enableSystem ? ['light', 'dark', 'system'] : ['light', 'dark'],
      setTheme,
    }),
    [enableSystem, resolvedTheme, setTheme, systemTheme, theme],
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeContextValue {
  return useContext(ThemeContext);
}
