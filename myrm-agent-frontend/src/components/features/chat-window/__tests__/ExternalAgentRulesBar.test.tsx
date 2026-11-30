import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { toast } from 'sonner';

import ExternalAgentRulesBar from '../ExternalAgentRulesBar';
import {
  listPermissionRules,
  revokeAllPermissionRules,
  revokePermissionRule,
  type PermissionRule,
} from '@/services/agentPermissionRules';
import useApprovalStore, { type ApprovalPayload } from '@/store/useApprovalStore';
import useChatStore from '@/store/useChatStore';

vi.mock('@/services/agentPermissionRules', () => ({
  listPermissionRules: vi.fn(),
  revokePermissionRule: vi.fn(),
  revokeAllPermissionRules: vi.fn(),
}));

vi.mock('sonner', () => ({ toast: { error: vi.fn() } }));

const translate = (key: string, values?: Record<string, string>) =>
  values === undefined ? key : `${key}:${JSON.stringify(values)}`;

vi.mock('next-intl', () => ({ useTranslations: () => translate, useLocale: () => 'en' }));

const HOUR = 3_600_000;

const rule = (id: string, overrides: Partial<PermissionRule> = {}): PermissionRule => ({
  id,
  agent: 'claude',
  kind: 'execute',
  label: `make ${id}`,
  expiresAt: Date.now() + HOUR,
  ...overrides,
});

const pendingApproval = (id: string): ApprovalPayload => ({
  approval_id: id,
  user_id: 'user-1',
  action_type: 'external_agent_permission',
  status: 'PENDING',
  severity: 'warning',
});

const standing = (...rules: PermissionRule[]) => vi.mocked(listPermissionRules).mockResolvedValue(rules);

const renderBar = async () => {
  render(<ExternalAgentRulesBar />);
  await act(async () => {});
};

beforeEach(() => {
  vi.clearAllMocks();
  useChatStore.setState({ chatId: 'chat-1' });
  useApprovalStore.setState({ queue: [], isOpen: false });
  standing();
});

afterEach(cleanup);

describe('ExternalAgentRulesBar', () => {
  it('shows nothing while no rule stands', async () => {
    await renderBar();

    expect(screen.queryByTestId('external-agent-rules-bar')).not.toBeInTheDocument();
    expect(listPermissionRules).toHaveBeenCalledWith('chat-1');
  });

  it('asks about no rules when there is no chat', async () => {
    useChatStore.setState({ chatId: undefined });

    await renderBar();

    expect(listPermissionRules).not.toHaveBeenCalled();
    expect(screen.queryByTestId('external-agent-rules-bar')).not.toBeInTheDocument();
  });

  it('says what each agent may do without asking, the command as given and the folders as granted', async () => {
    standing(rule('test'), rule('web', { kind: 'edit', agent: 'codex', label: '/work/web, /work/api' }));

    await renderBar();

    expect(screen.getByText('label')).toBeInTheDocument();
    expect(screen.getByText('execute:{"agent":"claude","command":"make test"}')).toBeInTheDocument();
    expect(screen.getByText('edit:{"agent":"codex","folders":"/work/web, /work/api"}')).toBeInTheDocument();
  });

  it('asks again when the first rule lapses, so a lapsed rule does not stay on the bar', async () => {
    vi.useFakeTimers();
    try {
      standing(rule('test', { expiresAt: Date.now() + 10 * 60_000 }), rule('lint', { expiresAt: Date.now() + HOUR }));
      await renderBar();
      expect(listPermissionRules).toHaveBeenCalledTimes(1);

      standing(rule('lint', { expiresAt: Date.now() + HOUR }));
      await act(async () => {
        await vi.advanceTimersByTimeAsync(10 * 60_000 - 1);
      });
      expect(listPermissionRules).toHaveBeenCalledTimes(1);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(1_001);
      });

      expect(listPermissionRules).toHaveBeenCalledTimes(2);
      expect(screen.queryByText(/make test/)).not.toBeInTheDocument();
      expect(screen.getByText(/make lint/)).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it('does not ask more than twice a minute about a rule the server still lists after it should have lapsed', async () => {
    vi.useFakeTimers();
    try {
      standing(rule('late', { expiresAt: Date.now() - 5_000 }));
      await renderBar();
      expect(listPermissionRules).toHaveBeenCalledTimes(1);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(29_000);
      });
      expect(listPermissionRules).toHaveBeenCalledTimes(1);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(1_001);
      });
      expect(listPermissionRules).toHaveBeenCalledTimes(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('shows nothing when the rules cannot be read', async () => {
    vi.mocked(listPermissionRules).mockRejectedValue(new Error('offline'));

    await renderBar();

    expect(screen.queryByTestId('external-agent-rules-bar')).not.toBeInTheDocument();
  });

  it('asks again when an approval comes or goes, since that is when a rule is given', async () => {
    await renderBar();
    expect(listPermissionRules).toHaveBeenCalledTimes(1);

    await act(async () => useApprovalStore.setState({ queue: [pendingApproval('a-1')] }));
    expect(listPermissionRules).toHaveBeenCalledTimes(2);

    standing(rule('test'));
    await act(async () => useApprovalStore.setState({ queue: [] }));

    expect(listPermissionRules).toHaveBeenCalledTimes(3);
    expect(await screen.findByTestId('external-agent-rules-bar')).toBeInTheDocument();
  });

  it('shows none of the rules of the chat just left while the next chat is still being asked about', async () => {
    standing(rule('first'));
    await renderBar();
    expect(screen.getByText(/make first/)).toBeInTheDocument();

    vi.mocked(listPermissionRules).mockReturnValue(new Promise(() => {}));
    await act(async () => useChatStore.setState({ chatId: 'chat-2' }));

    expect(screen.queryByTestId('external-agent-rules-bar')).not.toBeInTheDocument();
  });

  it('shows no rule of the chat the person has already left', async () => {
    let answerFirstChat: (rules: PermissionRule[]) => void = () => {};
    vi.mocked(listPermissionRules).mockImplementation((chatId) =>
      chatId === 'chat-1'
        ? new Promise((resolve) => {
            answerFirstChat = resolve;
          })
        : Promise.resolve([]),
    );
    await renderBar();

    await act(async () => useChatStore.setState({ chatId: 'chat-2' }));
    await act(async () => answerFirstChat([rule('first')]));

    expect(screen.queryByTestId('external-agent-rules-bar')).not.toBeInTheDocument();
  });

  describe('taking a rule back', () => {
    it('takes the one named back and shows what remains', async () => {
      standing(rule('test'), rule('lint'));
      vi.mocked(revokePermissionRule).mockResolvedValue([rule('lint')]);
      await renderBar();

      await act(async () => {
        fireEvent.click(screen.getAllByRole('button', { name: 'revoke' })[0]);
      });

      expect(revokePermissionRule).toHaveBeenCalledWith('chat-1', 'test');
      expect(screen.queryByText(/make test/)).not.toBeInTheDocument();
      expect(screen.getByText(/make lint/)).toBeInTheDocument();
    });

    it('offers to take everything back only when more than one rule stands', async () => {
      standing(rule('test'));
      await renderBar();
      expect(screen.queryByRole('button', { name: 'revokeAll' })).not.toBeInTheDocument();
      cleanup();

      standing(rule('test'), rule('lint'));
      await renderBar();

      expect(screen.getByRole('button', { name: 'revokeAll' })).toBeInTheDocument();
    });

    it('takes every rule back at once and goes away', async () => {
      standing(rule('test'), rule('lint'));
      vi.mocked(revokeAllPermissionRules).mockResolvedValue([]);
      await renderBar();

      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'revokeAll' }));
      });

      expect(revokeAllPermissionRules).toHaveBeenCalledWith('chat-1');
      expect(screen.queryByTestId('external-agent-rules-bar')).not.toBeInTheDocument();
    });

    it('keeps the rules and says so when taking one back fails', async () => {
      standing(rule('test'));
      vi.mocked(revokePermissionRule).mockRejectedValue(new Error('offline'));
      vi.spyOn(console, 'error').mockImplementation(() => {});
      await renderBar();

      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'revoke' }));
      });

      await waitFor(() => expect(toast.error).toHaveBeenCalledWith('revokeFailed'));
      expect(screen.getByText(/make test/)).toBeInTheDocument();
    });

    it('does not take a second rule back while one is being taken back', async () => {
      standing(rule('test'), rule('lint'));
      vi.mocked(revokePermissionRule).mockReturnValue(new Promise(() => {}));
      await renderBar();

      await act(async () => {
        fireEvent.click(screen.getAllByRole('button', { name: 'revoke' })[0]);
      });

      for (const button of screen.getAllByRole('button')) {
        expect(button).toBeDisabled();
      }
      expect(revokePermissionRule).toHaveBeenCalledTimes(1);
    });
  });
});
