import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { PolymorphicApprovalCard } from '@/components/approval/PolymorphicApprovalCard';
import type { ApprovalPayload, ApprovalPayloadData } from '@/store/useApprovalStore';
import { makeApproval } from './approvalKit';

vi.mock('next-intl', async () => (await import('./approvalStubs')).nextIntlModule);
vi.mock('next/navigation', () => ({ useRouter: () => ({ push: vi.fn() }) }));
vi.mock('sonner', () => ({ toast: { custom: vi.fn(), dismiss: vi.fn(), error: vi.fn() } }));
vi.mock('@/store/useApprovalStore', () => ({
  default: (select: (state: { hideDrawer: () => void }) => unknown) => select({ hideDrawer: vi.fn() }),
}));
vi.mock(
  '@/components/features/app-shell/lazy-monaco-editor',
  async () => (await import('./approvalStubs')).monacoModule,
);

afterEach(cleanup);

const T = {
  reject: 'toolApproval.reject',
  approve: 'toolApproval.approve',
  allowAlways: 'toolApproval.allowAlways',
  comment: 'toolApproval.commentsOptional',
};

const renderCard = (approval: ApprovalPayload, isSubmitting = false) => {
  const onResolve = vi.fn().mockResolvedValue(undefined);
  const view = render(
    <PolymorphicApprovalCard approval={approval} onResolve={onResolve} isSubmitting={isSubmitting} />,
  );
  return { ...view, onResolve };
};

const click = async (name: string | RegExp) => {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name }));
  });
};
const queryButton = (name: string) => screen.queryByRole('button', { name });

const subagent = (extra: ApprovalPayloadData = {}) => makeApproval('subagent_approval', extra);

describe('PolymorphicApprovalCard', () => {
  describe('the subagent task id', () => {
    it('is carried by the review layout, the payload one first', () => {
      const approval = subagent({ subagent_task_id: 'task-payload' });
      approval.subagent_task_id = 'task-approval';
      const { container } = renderCard(approval);

      expect(container.firstElementChild?.getAttribute('data-subagent-task-id')).toBe('task-payload');
    });

    it('falls back to the task id of the approval, and is absent without one', () => {
      const withApprovalId = subagent();
      withApprovalId.subagent_task_id = 'task-approval';
      expect(renderCard(withApprovalId).container.firstElementChild?.getAttribute('data-subagent-task-id')).toBe(
        'task-approval',
      );
      cleanup();

      expect(renderCard(subagent()).container.firstElementChild?.hasAttribute('data-subagent-task-id')).toBe(false);
    });
  });

  describe('the banners', () => {
    it('shows none for an approval nothing is wrong with', () => {
      const { container } = renderCard(subagent());

      expect(screen.queryByTestId('spend-protection-banner')).toBeNull();
      expect(screen.queryByTestId('destructive-confirmation-banner')).toBeNull();
      expect(container.textContent).not.toContain('toolApproval.autoModeSuspended.title');
      expect(container.textContent).not.toContain('toolApproval.sociallyIrreversible.title');
      expect(container.textContent).not.toContain('toolApproval.smartDenied.title');
    });

    it('shows the one each review flag calls for', () => {
      const { container } = renderCard(
        subagent({
          reviewConfigs: [
            { isSpend: true, spendAmount: 3, autoModeSuspended: 'consecutive', sociallyIrreversible: true },
            { smartDenied: true, irreversibleDestructive: true },
          ],
        }),
      );

      expect(screen.getByTestId('spend-protection-banner')).toBeDefined();
      expect(screen.getByTestId('destructive-confirmation-banner')).toBeDefined();
      expect(container.textContent).toContain('toolApproval.autoModeSuspended.consecutiveReason');
      expect(container.textContent).toContain('toolApproval.sociallyIrreversible.title');
      expect(container.textContent).toContain('toolApproval.smartDenied.title');
    });

    it('keeps an irreversible action locked until its banner is confirmed, and unlocks it on CONFIRM', async () => {
      const { onResolve } = renderCard(
        subagent({ reviewConfigs: [{ irreversibleDestructive: true, snapshotId: 'snap-1' }] }),
      );
      const confirm = screen.getByRole('button', { name: 'toolApproval.irreversibleDestructive.confirmButton' });
      expect((confirm as HTMLButtonElement).disabled).toBe(true);

      const input = screen.getByTestId('destructive-confirmation-banner').querySelector('input') as HTMLInputElement;
      fireEvent.change(input, { target: { value: 'CONFIRM' } });
      expect((confirm as HTMLButtonElement).disabled).toBe(false);
      await click('toolApproval.irreversibleDestructive.confirmButton');

      expect(onResolve).toHaveBeenCalledTimes(1);
      expect(onResolve.mock.calls[0][0]).toBe('approve');
    });

    it('locks the confirmation input while a decision is being submitted', () => {
      renderCard(subagent({ reviewConfigs: [{ irreversibleDestructive: true }] }), true);

      const input = screen.getByTestId('destructive-confirmation-banner').querySelector('input') as HTMLInputElement;
      expect(input.disabled).toBe(true);
    });
  });

  describe('the comment', () => {
    it('is sent with a rejection and as guidance with an approval', async () => {
      const { onResolve } = renderCard(subagent());

      fireEvent.change(screen.getByLabelText(T.comment), { target: { value: 'be careful' } });
      await click(T.reject);
      await click(T.approve);

      expect(onResolve.mock.calls[0]).toEqual(['reject', 'be careful', undefined, { feedback: 'be careful' }]);
      expect(onResolve.mock.calls[1][1]).toBe('be careful');
      expect(onResolve.mock.calls[1][3]).toMatchObject({ guidance: 'be careful' });
    });

    it('is bound to the approval it belongs to', () => {
      renderCard(makeApproval('unknown', {}, { approval_id: 'appr-42' }));

      expect(screen.getByLabelText(T.comment).getAttribute('id')).toBe('comment-appr-42');
    });
  });

  describe('the meta bar', () => {
    it('offers the way back to the chat the approval came from', () => {
      renderCard(makeApproval('unknown', {}, { chat_id: 'chat-1' }));

      expect(queryButton('notifications.jumpToChatAria')).not.toBeNull();
    });

    it('is absent for an approval without a chat or expiry', () => {
      renderCard(makeApproval('unknown', {}));

      expect(queryButton('notifications.jumpToChatAria')).toBeNull();
    });
  });

  describe('a tool clarification', () => {
    it('starts the editor from the failed arguments and approves what the editor holds', async () => {
      const { onResolve } = renderCard(makeApproval('tool_clarification', { content: { path: '/a' } as never }));
      const editor = screen.getByTestId('editor') as HTMLTextAreaElement;
      expect(editor.value).toBe(JSON.stringify({ path: '/a' }, null, 2));

      fireEvent.change(editor, { target: { value: '{"path":"/b"}' } });
      await click(T.approve);

      expect(onResolve.mock.calls[0][2]).toEqual({ path: '/b' });
    });

    it('starts the editor from an empty object when the payload has no arguments', () => {
      renderCard(makeApproval('tool_clarification', {}));

      expect((screen.getByTestId('editor') as HTMLTextAreaElement).value).toBe('{}');
    });
  });

  describe('always allowing', () => {
    it('is never offered for a subagent approval: it answers the pending calls once, whatever the review flags', () => {
      for (const extra of [
        {},
        { reviewConfigs: [{ hideAllowAlways: true }] },
        { reviewConfigs: [{ isSpend: true }] },
      ]) {
        renderCard(subagent(extra));

        expect(queryButton(T.allowAlways)).toBeNull();
        cleanup();
      }
    });

    it('is not offered for an approval of an unknown kind either', () => {
      renderCard(makeApproval('unknown', {}));

      expect(queryButton(T.allowAlways)).toBeNull();
    });
  });
});
