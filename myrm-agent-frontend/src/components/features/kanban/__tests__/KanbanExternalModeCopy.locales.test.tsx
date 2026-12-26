import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { AutonomyLimit } from '@/components/features/settings/sections/integration/externalAgentModel';
import en from '../../../../../locales/en.json';
import zh from '../../../../../locales/zh.json';
import KanbanExternalModeField from '../KanbanExternalModeField';

const intl = vi.hoisted(() => ({ locale: 'en' as 'en' | 'zh' }));
const autonomy = vi.hoisted(() => ({ value: 'host' as AutonomyLimit }));
vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => intl.locale));
vi.mock('../useExternalAgentAutonomy', () => ({
  useExternalAgentAutonomy: () => autonomy.value,
  useExternalAgentAskProof: () => true,
}));

/** What a person reads in each interface language; a missing key would show here as a raw key path instead. */
const COPY = {
  en: {
    label: 'Permission mode',
    safe: 'Ask first',
    allowAll: 'Full Autonomy',
    title: 'Let my-gemini act without asking?',
    body: 'On this task, my-gemini will change files, run commands and reach the network without asking you first. This can only be chosen when the task is created.',
    limit: {
      none: 'It runs with your own access to this computer, and nothing else holds it back.',
      host: 'Every request it makes is approved automatically, whatever it asks for.',
      sandbox:
        'It stays inside the limits my-gemini sets for its own workspace; anything beyond them fails instead of asking you.',
    },
    confirm: 'Let it act without asking',
    cancel: 'Keep asking me',
    hint: 'It will not wait for your approval.',
  },
  zh: {
    label: '权限模式',
    safe: '先询问',
    allowAll: '完全自主',
    title: '让 my-gemini 无需询问直接执行？',
    body: '在这个任务里，my-gemini 修改文件、执行命令、访问网络之前都不会再问你。这个选择只能在创建任务时做出。',
    limit: {
      none: '它会以你本人对这台电脑的权限运行，没有其他限制。',
      host: '它提出的每个请求都会被自动批准，不论请求的是什么。',
      sandbox: '它只能在 my-gemini 为自己的工作区划定的范围内行动，超出范围的操作会直接失败，而不是来问你。',
    },
    confirm: '让它自行执行',
    cancel: '继续询问我',
    hint: '它不会再等你审批。',
  },
} as const;

describe.each(['en', 'zh'] as const)('permission mode copy in %s', (locale) => {
  const copy = COPY[locale];

  it('words the choice and its reminder', () => {
    intl.locale = locale;
    render(<KanbanExternalModeField agent="my-gemini" value="allow_all" onChange={vi.fn()} />);

    const select = screen.getByLabelText(copy.label) as HTMLSelectElement;
    expect([...select.options].map((option) => option.textContent)).toEqual([copy.safe, copy.allowAll]);
    expect(screen.getByTestId('kanban-create-external-mode-hint').textContent).toBe(copy.hint);
  });

  it.each(['none', 'host', 'sandbox'] as const)(
    'words the confirmation for an agent where Full Autonomy leaves %s standing',
    async (limit) => {
      intl.locale = locale;
      autonomy.value = limit;
      render(<KanbanExternalModeField agent="my-gemini" value="safe" onChange={vi.fn()} />);

      await userEvent.selectOptions(screen.getByLabelText(copy.label), 'allow_all');

      const dialog = await screen.findByRole('alertdialog');
      expect(dialog.textContent).toContain(copy.title);
      expect(dialog.textContent).toContain(copy.body);
      expect(dialog.textContent).toContain(copy.limit[limit]);
      expect(screen.getByTestId('confirm-dialog-confirm').textContent).toBe(copy.confirm);
      expect(screen.getByTestId('confirm-dialog-cancel').textContent).toBe(copy.cancel);
    },
  );
});

describe.each([
  ['en', en, /unless you choose Full Autonomy for that task/, /always ask first/],
  ['zh', zh, /除非你在创建那个任务时为它选了完全自主/, /不论哪种模式/],
] as const)('what Settings says about board tasks in %s', (_, bundle, perTaskChoice, neverChanges) => {
  it.each(['permissionHintAsk', 'permissionHintAskDeclared'] as const)(
    '%s points to the choice made when a task is created, not to a rule that never changes',
    (key) => {
      const hint = bundle.settings.developer.externalAgents[key];

      expect(hint).toMatch(perTaskChoice);
      expect(hint).not.toMatch(neverChanges);
    },
  );
});
