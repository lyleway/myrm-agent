/** @vitest-environment jsdom */
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { render, screen } from '@testing-library/react';
import { IntlProvider, useTranslations, type AbstractIntlMessages } from 'use-intl';
import { describe, expect, it, vi } from 'vitest';
import { humanizeToolLine } from '@/lib/humanize';

// This suite verifies the real IntlProvider shell bundle; bypass the global identity mock.
vi.mock('use-intl', async (importOriginal) => await importOriginal());

const shellRoot = join(process.cwd(), 'locales/namespaces');

function readShell(locale: 'en' | 'zh'): AbstractIntlMessages {
  return JSON.parse(readFileSync(join(shellRoot, locale, 'shell.json'), 'utf-8')) as AbstractIntlMessages;
}

function ShellProbe() {
  const tHumanize = useTranslations('humanize');
  const tNotifications = useTranslations('notifications');
  const tRiskRules = useTranslations('settings.securityPolicy.riskRules');
  const lines = [
    humanizeToolLine('bash_tool', { command: 'ls' }, tHumanize, 'progress'),
    humanizeToolLine('mcp__github__list_issues', {}, tHumanize, 'approval'),
    tNotifications('messageDeadLettered', { channel: 'telegram', reason: 'timeout' }),
    tNotifications('mcpAuthRequired', { server: 'GitHub' }),
    tNotifications('oauthReauthRequired', { issuer: 'Google' }),
    tRiskRules('blockedTitle'),
    tRiskRules('blockedDescription', { rules: 'Email address' }),
    tRiskRules('rules.email_address.name'),
  ];
  return <div data-testid="shell-probe">{lines.join(' | ')}</div>;
}

describe.each([
  ['en', ['Run ls', 'requires re-authorization', 'Content blocked by risk rules', 'Email address']],
  ['zh', ['运行 ls', '需要重新授权', '内容已被风控规则拦截', '邮箱地址']],
] as const)('chat shell locale runtime (%s)', (locale, expectedTexts) => {
  it('mounts IntlProvider with the generated shell bundle without MISSING_MESSAGE', () => {
    const errors: string[] = [];
    render(
      <IntlProvider
        locale={locale}
        messages={readShell(locale)}
        timeZone="UTC"
        onError={(error) => errors.push(String(error.code))}
      >
        <ShellProbe />
      </IntlProvider>,
    );

    expect(errors).toEqual([]);
    const content = screen.getByTestId('shell-probe').textContent ?? '';
    for (const expected of expectedTexts) {
      expect(content).toContain(expected);
    }
    expect(content).not.toContain('humanize.');
    expect(content).not.toContain('notifications.');
    expect(content).not.toContain('riskRules.');
  });
});
