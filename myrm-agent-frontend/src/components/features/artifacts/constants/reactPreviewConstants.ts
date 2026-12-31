/**
 * React 预览配置常量：离线白名单模块（与运行时构建共享 shared/config 清单）、Tailwind v4 主题与基础样式。
 */
import previewModules from '@shared/config/react-preview-modules.json';

export const PRESET_PREVIEW_MODULES = previewModules.modules as readonly string[];
export const PREVIEW_MODULE_ALIASES = previewModules.aliases as Readonly<Record<string, string>>;
export const RADIX_PREVIEW_MODULES = previewModules.radix as Readonly<Record<string, string>>;

export const PREVIEW_OFFLINE_MODULES: ReadonlySet<string> = new Set([
  ...PRESET_PREVIEW_MODULES,
  ...Object.keys(PREVIEW_MODULE_ALIASES),
  ...Object.keys(RADIX_PREVIEW_MODULES),
]);

function isCssImport(specifier: string): boolean {
  return specifier.startsWith('.') && specifier.endsWith('.css');
}

export function isPreviewModuleAllowed(specifier: string): boolean {
  return PREVIEW_OFFLINE_MODULES.has(specifier) || isCssImport(specifier);
}

/** Tailwind v4 browser JIT 的主题入口（无外网、无配置文件，只声明 shadcn 语义色与圆角）。 */
export const PREVIEW_TAILWIND_CSS = `@import "tailwindcss";
@custom-variant dark (&:where(.dark, .dark *));

@theme {
  --color-background: hsl(0 0% 100%);
  --color-foreground: hsl(222.2 84% 4.9%);
  --color-card: hsl(0 0% 100%);
  --color-card-foreground: hsl(222.2 84% 4.9%);
  --color-popover: hsl(0 0% 100%);
  --color-popover-foreground: hsl(222.2 84% 4.9%);
  --color-primary: hsl(222.2 47.4% 11.2%);
  --color-primary-foreground: hsl(210 40% 98%);
  --color-secondary: hsl(210 40% 96.1%);
  --color-secondary-foreground: hsl(222.2 47.4% 11.2%);
  --color-muted: hsl(210 40% 96.1%);
  --color-muted-foreground: hsl(215.4 16.3% 46.9%);
  --color-accent: hsl(210 40% 96.1%);
  --color-accent-foreground: hsl(222.2 47.4% 11.2%);
  --color-destructive: hsl(0 84.2% 60.2%);
  --color-destructive-foreground: hsl(210 40% 98%);
  --color-border: hsl(214.3 31.8% 91.4%);
  --color-input: hsl(214.3 31.8% 91.4%);
  --color-ring: hsl(222.2 84% 4.9%);
  --radius-lg: 0.5rem;
  --radius-md: calc(0.5rem - 2px);
  --radius-sm: calc(0.5rem - 4px);
}`;

/** 预览文档的基础排版与动画样式（不依赖 Tailwind 构建期扫描）。 */
export const PREVIEW_BASE_CSS = `
html, body, #root { height: 100%; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  background: var(--preview-bg, #ffffff);
  color: var(--preview-fg, #0f172a);
}
.animate-in { animation: fadeIn 0.2s ease-out; }
@keyframes fadeIn {
  from { opacity: 0; transform: translateY(-4px); }
  to { opacity: 1; transform: translateY(0); }
}
::-webkit-scrollbar { width: 6px; height: 6px; }
::-webkit-scrollbar-track { background: transparent; }
::-webkit-scrollbar-thumb { background: rgba(155, 155, 155, 0.5); border-radius: 3px; }
::-webkit-scrollbar-thumb:hover { background: rgba(155, 155, 155, 0.7); }
`;

/** 暗色主题覆盖：html.dark 由 ReactPreview 传入的 isDarkMode 控制。 */
export const PREVIEW_DARK_BASE_CSS = `
html.dark {
  color-scheme: dark;
  --preview-bg: #0f172a;
  --preview-fg: #f8fafc;
  --color-background: hsl(222.2 84% 4.9%);
  --color-foreground: hsl(210 40% 98%);
  --color-card: hsl(222.2 84% 4.9%);
  --color-card-foreground: hsl(210 40% 98%);
  --color-popover: hsl(222.2 84% 4.9%);
  --color-popover-foreground: hsl(210 40% 98%);
  --color-primary: hsl(210 40% 98%);
  --color-primary-foreground: hsl(222.2 47.4% 11.2%);
  --color-secondary: hsl(217.2 32.6% 17.5%);
  --color-secondary-foreground: hsl(210 40% 98%);
  --color-muted: hsl(217.2 32.6% 17.5%);
  --color-muted-foreground: hsl(215 20.2% 65.1%);
  --color-accent: hsl(217.2 32.6% 17.5%);
  --color-accent-foreground: hsl(210 40% 98%);
  --color-destructive: hsl(0 62.8% 30.6%);
  --color-destructive-foreground: hsl(210 40% 98%);
  --color-border: hsl(217.2 32.6% 17.5%);
  --color-input: hsl(217.2 32.6% 17.5%);
  --color-ring: hsl(212.7 26.8% 83.9%);
}
`;
