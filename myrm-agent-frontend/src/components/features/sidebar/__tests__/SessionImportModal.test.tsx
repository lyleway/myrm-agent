import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { getSessionAgents, importAgentSession, listAgentSessions } from '@/services/agentSessions';
import type { SavedSession, SessionAgent, SessionAgentCatalog } from '@/services/agentSessionTypes';
import { importTranscriptJson } from '@/services/sessionImport';
import useChatStore from '@/store/useChatStore';
import { deferred } from '@/test-utils/deferred';

import SessionImportModal, { SessionImportModal as NamedSessionImportModal } from '../SessionImportModal';

const state = vi.hoisted(() => ({ locale: 'en' as 'en' | 'zh', push: vi.fn() }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => state.locale));
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: state.push }) }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/services/sessionImport', () => ({ importTranscriptFile: vi.fn(), importTranscriptJson: vi.fn() }));
vi.mock('@/services/agentSessions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/agentSessions')>()),
  getSessionAgents: vi.fn(),
  listAgentSessions: vi.fn(),
  importAgentSession: vi.fn(),
}));

const CLAUDE: SessionAgent = { name: 'claude', backend: 'claude', needsFolder: false };
const GEMINI: SessionAgent = { name: 'gemini', backend: 'acp', needsFolder: true };

const catalog = (agents: SessionAgent[], available = true): SessionAgentCatalog => ({
  available,
  reason: available ? null : 'remote',
  agents,
});

const saved = (sessionId: string, title = `Talk ${sessionId}`): SavedSession => ({
  sessionId,
  title,
  cwd: '/Users/me/api',
  createdAt: 1_700_000_000,
  updatedAt: 1_700_000_100,
  chatId: null,
  taskId: null,
});

const transcriptResult = {
  ok: true,
  chat_id: 'chat-file',
  title: 'Pasted talk',
  turns_count: 1,
  source_platform: 'claude',
  raw_tokens_estimate: 10,
  clean_tokens_estimate: 6,
  reduction_ratio: 0.4,
};

function setup(props: { open?: boolean } = {}) {
  const onOpenChange = vi.fn();
  const onImportSuccess = vi.fn();
  const ui = (open: boolean) => (
    <SessionImportModal open={open} onOpenChange={onOpenChange} onImportSuccess={onImportSuccess} />
  );
  const view = render(ui(props.open ?? true));
  return { onOpenChange, onImportSuccess, user: userEvent.setup(), reopen: (open: boolean) => view.rerender(ui(open)) };
}

const tab = (name: string) => screen.getByRole('button', { name });
const tabStrip = () => screen.getByRole('group', { name: 'Where the conversation is saved' });

beforeEach(() => {
  state.locale = 'en';
  state.push.mockReset();
  vi.mocked(getSessionAgents).mockReset();
  vi.mocked(listAgentSessions).mockReset();
  vi.mocked(importAgentSession).mockReset();
  vi.mocked(importTranscriptJson).mockReset();
  useChatStore.setState({ agentConfig: null });
});

describe('what is shown before the server has said which tabs there are', () => {
  it("shows a placeholder and no tab, so the tabs never change under the user's hand", async () => {
    const answer = deferred<SessionAgentCatalog>();
    vi.mocked(getSessionAgents).mockReturnValue(answer.promise);
    vi.mocked(listAgentSessions).mockResolvedValue({ sessions: [saved('a')], nextCursor: null });
    setup();

    expect(await screen.findByTestId('import-loading')).toBeVisible();
    expect(screen.queryByTestId('import-tab-upload')).not.toBeInTheDocument();
    expect(screen.queryByTestId('import-file-input')).not.toBeInTheDocument();

    answer.resolve(catalog([CLAUDE]));
    expect(await screen.findByRole('button', { name: 'Import Talk a' })).toBeVisible();
    expect(screen.queryByTestId('import-loading')).not.toBeInTheDocument();
  });

  it('keeps the title and the explanation in view while it waits', () => {
    vi.mocked(getSessionAgents).mockReturnValue(deferred<SessionAgentCatalog>().promise);
    setup();

    expect(screen.getByText('Bring in a conversation')).toBeVisible();
    expect(screen.getByText(/Pick up a conversation you had in Claude Code, Codex/)).toBeVisible();
  });

  it('does nothing while it is closed', () => {
    setup({ open: false });

    expect(getSessionAgents).not.toHaveBeenCalled();
    expect(screen.queryByTestId('session-import-modal')).not.toBeInTheDocument();
  });

  it('is exported both by name and as the default', () => {
    expect(NamedSessionImportModal).toBe(SessionImportModal);
  });
});

describe('the tabs', () => {
  it('opens on the conversations of this computer when an agent keeps some', async () => {
    vi.mocked(getSessionAgents).mockResolvedValue(catalog([CLAUDE]));
    vi.mocked(listAgentSessions).mockResolvedValue({ sessions: [saved('a')], nextCursor: null });
    setup();

    expect(await screen.findByRole('button', { name: 'Import Talk a' })).toBeVisible();
    expect(
      within(tabStrip())
        .getAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual(['On this computer', 'Upload a file', 'Paste text']);
    expect(tab('On this computer')).toHaveAttribute('aria-pressed', 'true');
    expect(tab('Upload a file')).toHaveAttribute('aria-pressed', 'false');
  });

  it.each([
    [
      'a connection that may not read them',
      () => vi.mocked(getSessionAgents).mockResolvedValue(catalog([CLAUDE], false)),
    ],
    ['a computer with no agent that keeps them', () => vi.mocked(getSessionAgents).mockResolvedValue(catalog([]))],
    ['a server that does not answer', () => vi.mocked(getSessionAgents).mockRejectedValue(new Error('offline'))],
  ])('offers the file and the pasted text only to %s, and never asks the agents', async (_label, arrange) => {
    arrange();
    setup();

    expect(await screen.findByTestId('import-file-input')).toBeInTheDocument();
    expect(
      within(tabStrip())
        .getAllByRole('button')
        .map((button) => button.textContent),
    ).toEqual(['Upload a file', 'Paste text']);
    expect(tab('Upload a file')).toHaveAttribute('aria-pressed', 'true');
    expect(listAgentSessions).not.toHaveBeenCalled();
  });

  it('moves between the three, one at a time', async () => {
    vi.mocked(getSessionAgents).mockResolvedValue(catalog([CLAUDE]));
    vi.mocked(listAgentSessions).mockResolvedValue({ sessions: [saved('a')], nextCursor: null });
    const { user } = setup();
    await screen.findByRole('button', { name: 'Import Talk a' });

    await user.click(screen.getByTestId('import-tab-upload'));
    expect(screen.getByTestId('import-file-input')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Import Talk a' })).not.toBeInTheDocument();

    await user.click(screen.getByTestId('import-tab-paste'));
    expect(screen.getByTestId('import-paste-textarea')).toBeInTheDocument();
    expect(screen.queryByTestId('import-file-input')).not.toBeInTheDocument();

    await user.click(screen.getByTestId('import-tab-machine'));
    expect(await screen.findByRole('button', { name: 'Import Talk a' })).toBeVisible();
    expect(tab('On this computer')).toHaveAttribute('aria-pressed', 'true');
    expect(tab('Paste text')).toHaveAttribute('aria-pressed', 'false');
  });

  it('is worded in Chinese for a Chinese interface', async () => {
    state.locale = 'zh';
    vi.mocked(getSessionAgents).mockResolvedValue(catalog([CLAUDE]));
    vi.mocked(listAgentSessions).mockResolvedValue({ sessions: [], nextCursor: null });
    setup();

    expect(await screen.findByRole('button', { name: '本机会话' })).toBeVisible();
    expect(screen.getByRole('button', { name: '上传文件' })).toBeVisible();
    expect(screen.getByRole('button', { name: '粘贴文本' })).toBeVisible();
    expect(screen.getByText('导入会话')).toBeVisible();
  });
});

describe('a conversation brought in from an agent on this computer', () => {
  async function importFirst(agent: SessionAgent = CLAUDE, continues = true) {
    vi.mocked(getSessionAgents).mockResolvedValue(catalog([agent]));
    vi.mocked(listAgentSessions).mockResolvedValue({ sessions: [saved('a', 'Fix the build')], nextCursor: null });
    vi.mocked(importAgentSession).mockResolvedValue({ chatId: 'chat-1', created: true, continues });
    const handlers = setup();
    await handlers.user.click(await screen.findByRole('button', { name: 'Import Fix the build' }));
    await screen.findByText('Conversation brought in');
    return handlers;
  }

  it('says what was done and leaves the choice of what to do next to the user', async () => {
    await importFirst();

    expect(screen.getByText('Fix the build')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Open chat' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Continue with claude' })).toBeVisible();
    expect(state.push).not.toHaveBeenCalled();
    expect(useChatStore.getState().agentConfig?.forceExternalAgent).toBeUndefined();
  });

  it('opens the chat and closes the dialog, without sending anything to the agent', async () => {
    const { user, onOpenChange, onImportSuccess } = await importFirst();

    await user.click(screen.getByRole('button', { name: 'Open chat' }));

    expect(state.push).toHaveBeenCalledExactlyOnceWith('/chat-1');
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(onImportSuccess).toHaveBeenCalledExactlyOnceWith('chat-1');
    expect(useChatStore.getState().agentConfig?.forceExternalAgent).toBeUndefined();
  });

  it('sends what follows straight to the agent when asked to continue with it', async () => {
    const { user, onOpenChange, onImportSuccess } = await importFirst();

    await user.click(screen.getByRole('button', { name: 'Continue with claude' }));

    expect(useChatStore.getState().agentConfig?.forceExternalAgent).toBe('claude');
    expect(state.push).toHaveBeenCalledExactlyOnceWith('/chat-1');
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(onImportSuccess).toHaveBeenCalledExactlyOnceWith('chat-1');
  });

  it('keeps the rest of the agent settings when it continues with the agent', async () => {
    useChatStore.setState({
      agentConfig: {
        selectedSkillIds: ['skill-1'],
        skillConfigs: {},
        selectedMcpNames: ['docs'],
        systemPrompt: 'Be brief.',
        useGlobalInstruction: false,
      },
    });
    const { user } = await importFirst();

    await user.click(screen.getByRole('button', { name: 'Continue with claude' }));

    const config = useChatStore.getState().agentConfig;
    expect(config?.forceExternalAgent).toBe('claude');
    expect(config?.selectedSkillIds).toEqual(['skill-1']);
    expect(config?.systemPrompt).toBe('Be brief.');
  });

  it('offers no way to continue with an agent that cannot carry on', async () => {
    const { user } = await importFirst(CLAUDE, false);

    expect(screen.queryByRole('button', { name: /^Continue with/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Open chat' }));

    expect(state.push).toHaveBeenCalledExactlyOnceWith('/chat-1');
    expect(useChatStore.getState().agentConfig?.forceExternalAgent).toBeUndefined();
  });

  it('goes back to the list to bring in another', async () => {
    const { user } = await importFirst();

    await user.click(screen.getByRole('button', { name: 'Import another' }));

    expect(await screen.findByRole('button', { name: 'Import Fix the build' })).toBeVisible();
    expect(tab('On this computer')).toHaveAttribute('aria-pressed', 'true');
    expect(state.push).not.toHaveBeenCalled();
  });

  it('asks the folder of an agent that lists by folder before it shows anything', async () => {
    vi.mocked(getSessionAgents).mockResolvedValue(catalog([GEMINI]));
    vi.mocked(listAgentSessions).mockResolvedValue({ sessions: [saved('g1', 'Port it')], nextCursor: null });
    vi.mocked(importAgentSession).mockResolvedValue({ chatId: 'chat-g', created: true, continues: true });
    const { user } = setup();

    await user.type(await screen.findByLabelText('Project folder'), '/work/api{Enter}');
    await user.click(await screen.findByRole('button', { name: 'Import Port it' }));
    await user.click(await screen.findByRole('button', { name: 'Continue with gemini' }));

    expect(importAgentSession).toHaveBeenCalledExactlyOnceWith({
      agent: 'gemini',
      sessionId: 'g1',
      folder: '/work/api',
    });
    expect(useChatStore.getState().agentConfig?.forceExternalAgent).toBe('gemini');
    expect(state.push).toHaveBeenCalledExactlyOnceWith('/chat-g');
  });
});

describe('a conversation brought in from a file or from pasted text', () => {
  async function pasteAndImport() {
    vi.mocked(getSessionAgents).mockResolvedValue(catalog([]));
    vi.mocked(importTranscriptJson).mockResolvedValue(transcriptResult);
    const handlers = setup();
    await handlers.user.click(await screen.findByTestId('import-tab-paste'));
    await handlers.user.type(screen.getByTestId('import-paste-textarea'), 'hello');
    await handlers.user.click(screen.getByTestId('import-submit-btn'));
    await screen.findByTestId('import-result-stats');
    return handlers;
  }

  it('shows what was done in plain words, with no figure about tokens', async () => {
    await pasteAndImport();

    const card = screen.getByTestId('import-result-stats');
    expect(card).toHaveTextContent('Conversation brought in');
    expect(card).toHaveTextContent('1 round of conversation');
    expect(card).toHaveTextContent('Passwords and keys in it were removed.');
    expect(card).not.toHaveTextContent('%');
    expect(within(card).queryByRole('button', { name: /^Continue with/ })).not.toBeInTheDocument();
    expect(importTranscriptJson).toHaveBeenCalledExactlyOnceWith({ raw_content: 'hello' });
  });

  it('opens its chat', async () => {
    const { user, onOpenChange, onImportSuccess } = await pasteAndImport();

    await user.click(screen.getByTestId('import-resume-btn'));

    expect(state.push).toHaveBeenCalledExactlyOnceWith('/chat-file');
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(onImportSuccess).toHaveBeenCalledExactlyOnceWith('chat-file');
    expect(useChatStore.getState().agentConfig?.forceExternalAgent).toBeUndefined();
  });

  it('closes the dialog from the cancel button', async () => {
    vi.mocked(getSessionAgents).mockResolvedValue(catalog([]));
    const { user, onOpenChange } = setup();

    await user.click(await screen.findByRole('button', { name: 'Cancel' }));

    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
  });
});

describe('opening it again', () => {
  it('asks the server again and starts from the first tab, forgetting the last result', async () => {
    vi.mocked(getSessionAgents).mockResolvedValue(catalog([]));
    vi.mocked(importTranscriptJson).mockResolvedValue(transcriptResult);
    const { user, reopen } = setup();
    await user.click(await screen.findByTestId('import-tab-paste'));
    await user.type(screen.getByTestId('import-paste-textarea'), 'hello');
    await user.click(screen.getByTestId('import-submit-btn'));
    await screen.findByTestId('import-result-stats');

    reopen(false);
    await waitFor(() => expect(screen.queryByTestId('session-import-modal')).not.toBeInTheDocument());
    vi.mocked(getSessionAgents).mockResolvedValue(catalog([CLAUDE]));
    vi.mocked(listAgentSessions).mockResolvedValue({ sessions: [saved('a')], nextCursor: null });
    reopen(true);

    expect(await screen.findByRole('button', { name: 'Import Talk a' })).toBeVisible();
    expect(screen.queryByTestId('import-result-stats')).not.toBeInTheDocument();
    expect(getSessionAgents).toHaveBeenCalledTimes(2);
  });
});
