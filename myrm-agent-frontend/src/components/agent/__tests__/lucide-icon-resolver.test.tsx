import { render, screen } from '@testing-library/react';
import { Bot } from 'lucide-react';
import { describe, expect, it } from 'vitest';

import { findLucideIcon, resolveLucideIcon } from '../lucide-icon-resolver';

/** Every lucide: name emitted by built-in prebuilt agent assets in myrm-agent-server. */
const PREBUILT_AGENT_ICONS = [
  'clipboard-check',
  'database',
  'pen-tool',
  'microscope',
  'sparkles',
  'layout',
  'brain',
  'terminal',
  'stamp',
  'user-check',
  'code-2',
  'calculator',
  'shopping-bag',
  'store',
  'palette',
  'package',
  'file-spreadsheet',
  'line-chart',
  'layers',
  'trending-up',
  'headphones',
];

describe('lucide-icon-resolver', () => {
  it('resolves kebab-case and PascalCase names to the same component', () => {
    const kebab = findLucideIcon('check-square');
    expect(kebab).not.toBeNull();
    expect(findLucideIcon('CheckSquare')).toBe(kebab);
  });

  it('covers every icon used by built-in prebuilt agents', () => {
    for (const name of PREBUILT_AGENT_ICONS) {
      expect(findLucideIcon(name), name).not.toBeNull();
    }
  });

  it('returns null for unknown names so callers can pick their own fallback', () => {
    expect(findLucideIcon('definitely-not-an-icon')).toBeNull();
    expect(findLucideIcon('')).toBeNull();
  });

  it('falls back to Bot for unknown names', () => {
    expect(resolveLucideIcon('definitely-not-an-icon')).toBe(Bot);
  });

  it('renders the requested icon synchronously with given size and class', () => {
    const SunIcon = resolveLucideIcon('Sun');
    const { container } = render(<SunIcon size={12} className="probe" />);
    const svg = container.querySelector('svg');
    expect(svg).not.toBeNull();
    expect(svg?.getAttribute('width')).toBe('12');
    expect(svg?.getAttribute('class')).toContain('lucide-sun');
    expect(svg?.getAttribute('class')).toContain('probe');
    expect(screen.queryByText('definitely-not-an-icon')).toBeNull();
  });
});
