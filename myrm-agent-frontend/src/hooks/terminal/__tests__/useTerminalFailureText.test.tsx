/** @vitest-environment jsdom */
import { renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { TerminalRequestFailure } from '@/services/terminal';
import type { MockLocale } from '@/test-utils/realIntl';

const { intl } = vi.hoisted(() => ({ intl: { locale: 'en' as MockLocale } }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => intl.locale));

import { useTerminalFailureText } from '../useTerminalFailureText';

const WORDS: Record<MockLocale, Record<TerminalRequestFailure, string>> = {
  en: {
    unavailable: 'Terminals are not available on this connection.',
    workspaceMissing: 'This conversation has no workspace folder yet.',
    limit: 'Too many terminals are open. End one and try again.',
    notInstalled: 'This agent is not installed on this computer.',
    failed: 'The terminal could not be started. Please try again.',
  },
  zh: {
    unavailable: '当前连接不提供终端。',
    workspaceMissing: '此对话还没有工作区文件夹。',
    limit: '已打开的终端过多，请先结束一个再试。',
    notInstalled: '这台电脑上尚未安装该智能体。',
    failed: '无法启动终端，请重试。',
  },
};

describe('useTerminalFailureText', () => {
  beforeEach(() => {
    intl.locale = 'en';
  });

  describe.each<MockLocale>(['en', 'zh'])('in %s', (locale) => {
    it.each(Object.keys(WORDS[locale]) as TerminalRequestFailure[])(
      'words the failure %s for the person',
      (failure) => {
        intl.locale = locale;
        const { result } = renderHook(() => useTerminalFailureText());

        expect(result.current(failure)).toBe(WORDS[locale][failure]);
      },
    );
  });
});
