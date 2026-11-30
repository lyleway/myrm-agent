import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { RuleOffer } from '@/lib/approval/externalAgentPermission';
import { ExternalAgentRuleDialog } from '../ExternalAgentRuleDialog';

vi.mock('next-intl', async () => (await import('./approvalStubs')).nextIntlModule);

afterEach(cleanup);

const RULE = 'toolApproval.externalAgentPermission.rule';
const HOURS_8 = 28_800;

const COMMAND: RuleOffer = { kind: 'execute', label: 'make test', ttlSeconds: HOURS_8 };
const FOLDERS: RuleOffer = { kind: 'edit', label: '/work/api, /work/web', ttlSeconds: HOURS_8 };

const renderDialog = (offer: RuleOffer, { isLoading = false } = {}) => {
  const handlers = { onConfirm: vi.fn(), onOpenChange: vi.fn() };
  render(<ExternalAgentRuleDialog open agent="claude" offer={offer} isLoading={isLoading} {...handlers} />);
  return handlers;
};

const scopeOf = (ttlSeconds: number) => `${RULE}.limitScope:{"agent":"claude","hours":${ttlSeconds}}`;

describe('ExternalAgentRuleDialog', () => {
  it('says exactly which command will run without asking, and that nothing longer will', () => {
    renderDialog(COMMAND);

    expect(screen.getByText(`${RULE}.executeIntro:{"agent":"claude"}`)).toBeInTheDocument();
    expect(screen.getByText('make test')).toBeInTheDocument();
    expect(screen.getByText(`${RULE}.limitExecute`)).toBeInTheDocument();
    expect(screen.queryByText(`${RULE}.limitEdit`)).not.toBeInTheDocument();
  });

  it('names the folders whose files will change without asking, and what is never covered', () => {
    renderDialog(FOLDERS);

    expect(screen.getByText(`${RULE}.editIntro:{"agent":"claude"}`)).toBeInTheDocument();
    expect(screen.getByText('/work/api, /work/web')).toBeInTheDocument();
    expect(screen.getByText(`${RULE}.limitEdit`)).toBeInTheDocument();
    expect(screen.queryByText(`${RULE}.limitExecute`)).not.toBeInTheDocument();
  });

  it('states where and for how long the allow lasts', () => {
    renderDialog(COMMAND);

    expect(screen.getByText(scopeOf(8))).toBeInTheDocument();
  });

  it.each([
    [5_400, 2],
    [60, 1],
    [3_600, 1],
  ])('reads a rule of %i seconds as %i hour(s), never fewer than one', (ttlSeconds, hours) => {
    renderDialog({ ...COMMAND, ttlSeconds });

    expect(screen.getByText(scopeOf(hours))).toBeInTheDocument();
  });

  it('gives the allow only when the person confirms', () => {
    const { onConfirm, onOpenChange } = renderDialog(COMMAND);

    fireEvent.click(screen.getByRole('button', { name: 'toolApproval.cancel' }));

    expect(onConfirm).not.toHaveBeenCalled();
    expect(onOpenChange).toHaveBeenCalledWith(false);

    fireEvent.click(screen.getByRole('button', { name: `${RULE}.confirm` }));

    expect(onConfirm).toHaveBeenCalledTimes(1);
  });

  it('holds both answers while the decision is being sent', () => {
    renderDialog(COMMAND, { isLoading: true });

    expect(screen.getByRole('button', { name: 'toolApproval.cancel' })).toBeDisabled();
    expect(screen.getByRole('button', { name: `${RULE}.confirm` })).toBeDisabled();
  });
});
