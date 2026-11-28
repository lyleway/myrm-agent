/** @vitest-environment jsdom */
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { MockLocale } from '@/test-utils/realIntl';

const { intl } = vi.hoisted(() => ({ intl: { locale: 'en' as MockLocale } }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => intl.locale));

import { TerminalHelperKeys } from '../TerminalHelperKeys';
import { HELPER_KEYS } from '../terminalKeys';

const NAMES: Record<MockLocale, string[]> = {
  en: [
    'Escape',
    'Tab',
    'Interrupt (Ctrl+C)',
    'End of input (Ctrl+D)',
    'Up arrow',
    'Down arrow',
    'Left arrow',
    'Right arrow',
  ],
  zh: ['Esc 键', 'Tab 键', '中断（Ctrl+C）', '输入结束（Ctrl+D）', '上方向键', '下方向键', '左方向键', '右方向键'],
};

beforeEach(() => {
  intl.locale = 'en';
});

afterEach(() => {
  cleanup();
});

describe('TerminalHelperKeys', () => {
  it.each<MockLocale>(['en', 'zh'])('offers every key of the table, in its order, named in %s', (locale) => {
    intl.locale = locale;
    render(<TerminalHelperKeys onKey={vi.fn()} />);

    const buttons = within(screen.getByRole('toolbar')).getAllByRole('button');

    expect(buttons.map((button) => button.getAttribute('aria-label'))).toEqual(NAMES[locale]);
    expect(buttons).toHaveLength(HELPER_KEYS.length);
  });

  it('labels the row itself, in the language of the person', () => {
    intl.locale = 'zh';
    render(<TerminalHelperKeys onKey={vi.fn()} />);

    expect(screen.getByRole('toolbar', { name: '终端按键' })).toBeInTheDocument();
  });

  it('reports which key was pressed', async () => {
    const onKey = vi.fn();
    render(<TerminalHelperKeys onKey={onKey} />);

    await userEvent.click(screen.getByRole('button', { name: 'Interrupt (Ctrl+C)' }));
    await userEvent.click(screen.getByRole('button', { name: 'Left arrow' }));

    expect(onKey.mock.calls).toEqual([['interrupt'], ['left']]);
  });

  it('does not take the focus from the terminal, which would close the soft keyboard', () => {
    render(<TerminalHelperKeys onKey={vi.fn()} />);

    const notPrevented = fireEvent.mouseDown(screen.getByRole('button', { name: 'Tab' }));

    expect(notPrevented).toBe(false);
  });
});
