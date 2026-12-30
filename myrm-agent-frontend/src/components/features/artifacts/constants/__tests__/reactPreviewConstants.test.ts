import { describe, expect, it } from 'vitest';
import {
  PREVIEW_BASE_CSS,
  PREVIEW_MODULE_ALIASES,
  PREVIEW_OFFLINE_MODULES,
  PREVIEW_TAILWIND_CSS,
  PRESET_PREVIEW_MODULES,
  RADIX_PREVIEW_MODULES,
  isPreviewModuleAllowed,
} from '../reactPreviewConstants';

describe('offline preview whitelist', () => {
  it('includes the prebuilt runtime UI libraries', () => {
    for (const name of [
      'react',
      'react-dom',
      'react-dom/client',
      'lucide-react',
      'clsx',
      'tailwind-merge',
      'class-variance-authority',
      'zustand',
    ]) {
      expect(PRESET_PREVIEW_MODULES).toContain(name);
      expect(isPreviewModuleAllowed(name), name).toBe(true);
    }
  });

  it('maps every supported @radix-ui/react-* package to a unified radix-ui namespace', () => {
    const radixComponents = [
      'accordion',
      'alert-dialog',
      'avatar',
      'checkbox',
      'collapsible',
      'context-menu',
      'dialog',
      'dropdown-menu',
      'hover-card',
      'label',
      'menubar',
      'navigation-menu',
      'popover',
      'progress',
      'radio-group',
      'scroll-area',
      'select',
      'separator',
      'slider',
      'slot',
      'switch',
      'tabs',
      'toast',
      'toggle',
      'toggle-group',
      'tooltip',
    ];
    for (const component of radixComponents) {
      const pkg = `@radix-ui/react-${component}`;
      expect(RADIX_PREVIEW_MODULES, pkg).toHaveProperty(pkg);
      expect(isPreviewModuleAllowed(pkg), pkg).toBe(true);
    }
  });

  it('allows local cn aliases and relative CSS imports but rejects unknown packages', () => {
    for (const alias of Object.keys(PREVIEW_MODULE_ALIASES)) {
      expect(PREVIEW_OFFLINE_MODULES.has(alias)).toBe(true);
      expect(isPreviewModuleAllowed(alias)).toBe(true);
    }
    expect(isPreviewModuleAllowed('./styles.css')).toBe(true);
    expect(isPreviewModuleAllowed('axios')).toBe(false);
    expect(isPreviewModuleAllowed('recharts')).toBe(false);
    expect(isPreviewModuleAllowed('@radix-ui/react-unknown')).toBe(false);
  });
});

describe('offline preview styles', () => {
  it('uses the Tailwind v4 browser JIT entry and defines shadcn semantic colors', () => {
    expect(PREVIEW_TAILWIND_CSS).toContain('@import "tailwindcss";');
    expect(PREVIEW_TAILWIND_CSS).toContain('@theme {');
    for (const color of ['background', 'foreground', 'primary', 'secondary', 'destructive', 'muted', 'accent', 'card', 'border', 'input', 'ring']) {
      expect(PREVIEW_TAILWIND_CSS, color).toContain(`--color-${color}`);
    }
    expect(PREVIEW_TAILWIND_CSS).not.toContain('@tailwind base');
  });

  it('keeps base typography, animation and scrollbar styles', () => {
    expect(PREVIEW_BASE_CSS).toContain('.animate-in');
    expect(PREVIEW_BASE_CSS).toContain('@keyframes fadeIn');
    expect(PREVIEW_BASE_CSS).toContain('::-webkit-scrollbar');
  });
});
