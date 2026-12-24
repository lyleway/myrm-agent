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
vi.mock('../ExternalAgentRuleDialog', async () => (await import('./approvalStubs')).externalAgentRuleDialogModule);

afterEach(cleanup);

const ALLOW_ALWAYS = 'toolApproval.allowAlways';
const OFFER = { kind: 'execute', label: 'make test', ttlSeconds: 28_800 } as const;

const permission = (payload: ApprovalPayloadData = {}) =>
  makeApproval('external_agent_permission', { agent: 'claude', kind: 'execute', command: 'make test', ...payload });

const renderCard = (approval: ApprovalPayload, isSubmitting = false, decisionOnly = false) => {
  const onResolve = vi.fn().mockResolvedValue(undefined);
  render(
    <PolymorphicApprovalCard
      approval={approval}
      onResolve={onResolve}
      isSubmitting={isSubmitting}
      decisionOnly={decisionOnly}
    />,
  );
  return { onResolve };
};

const click = async (name: string) => {
  await act(async () => {
    fireEvent.click(screen.getByRole('button', { name }));
  });
};
const dialog = () => screen.getByTestId('ExternalAgentRuleDialog');

describe('an external agent permission request', () => {
  it('offers no always allow when the request qualifies for no standing rule', () => {
    renderCard(permission());

    expect(screen.queryByRole('button', { name: ALLOW_ALWAYS })).not.toBeInTheDocument();
    expect(screen.queryByTestId('ExternalAgentRuleDialog')).not.toBeInTheDocument();
  });

  it('offers it, with a dialog that is told the rule and the agent, when the request carries an offer', async () => {
    renderCard(permission({ ruleOffer: OFFER }));

    expect(dialog().getAttribute('data-open')).toBe('false');
    await click(ALLOW_ALWAYS);

    expect(dialog().getAttribute('data-open')).toBe('true');
    expect(dialog().getAttribute('data-agent')).toBe('claude');
    expect(JSON.parse(dialog().getAttribute('data-offer') ?? '{}')).toEqual(OFFER);
  });

  it('offers it for no other kind of approval, whatever the payload carries', () => {
    renderCard(makeApproval('knowledge_patch', { ruleOffer: OFFER }));

    expect(screen.queryByRole('button', { name: ALLOW_ALWAYS })).not.toBeInTheDocument();
    expect(screen.queryByTestId('ExternalAgentRuleDialog')).not.toBeInTheDocument();
  });

  it('approves once, without a standing allow, with the plain approve button', async () => {
    const { onResolve } = renderCard(permission({ ruleOffer: OFFER }));

    await click('toolApproval.approve');

    expect(onResolve).toHaveBeenCalledExactlyOnceWith('approve', '', undefined, {
      guidance: undefined,
      action_digest: undefined,
      actionDigest: undefined,
    });
  });

  it('gives the standing allow along with the approval and the comment, and closes the dialog', async () => {
    const { onResolve } = renderCard(permission({ ruleOffer: OFFER }));
    fireEvent.change(screen.getByPlaceholderText('toolApproval.addCommentPlaceholder'), {
      target: { value: 'only this once more' },
    });
    await click(ALLOW_ALWAYS);

    await click('confirm rule');

    expect(onResolve).toHaveBeenCalledExactlyOnceWith('approve', 'only this once more', undefined, {
      allow_always: true,
    });
    expect(dialog().getAttribute('data-open')).toBe('false');
  });

  it('decides nothing when the dialog is dismissed', async () => {
    const { onResolve } = renderCard(permission({ ruleOffer: OFFER }));
    await click(ALLOW_ALWAYS);

    await click('close rule dialog');

    expect(dialog().getAttribute('data-open')).toBe('false');
    expect(onResolve).not.toHaveBeenCalled();
  });

  it('tells the dialog while a decision is being submitted', () => {
    renderCard(permission({ ruleOffer: OFFER }), true);

    expect(dialog().getAttribute('data-loading')).toBe('true');
  });
});

describe('an external agent permission request decided on a paired phone', () => {
  it('shows no note field and offers no standing allow, though the request carries an offer', () => {
    renderCard(permission({ ruleOffer: OFFER }), false, true);

    expect(screen.queryByPlaceholderText('toolApproval.addCommentPlaceholder')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: ALLOW_ALWAYS })).not.toBeInTheDocument();
    expect(screen.queryByTestId('ExternalAgentRuleDialog')).not.toBeInTheDocument();
  });

  it('still approves once with no note and no standing allow', async () => {
    const { onResolve } = renderCard(permission({ ruleOffer: OFFER }), false, true);

    await click('toolApproval.approve');

    expect(onResolve).toHaveBeenCalledExactlyOnceWith('approve', '', undefined, {
      guidance: undefined,
      action_digest: undefined,
      actionDigest: undefined,
    });
  });

  it('still rejects once', async () => {
    const { onResolve } = renderCard(permission({ ruleOffer: OFFER }), false, true);

    await click('toolApproval.reject');

    expect(onResolve).toHaveBeenCalledExactlyOnceWith('reject', '', undefined, { feedback: undefined });
  });
});
