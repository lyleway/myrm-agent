'use client';

import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { PolymorphicApprovalCard } from '../PolymorphicApprovalCard';
import type { ApprovalPayload } from '@/store/useApprovalStore';

vi.mock('next-intl', () => ({
  useTranslations: (namespace: string) => (key: string) => `${namespace}.${key}`,
  useLocale: () => 'en',
}));

function renderCard(approval: ApprovalPayload) {
  return render(
    <PolymorphicApprovalCard approval={approval} onResolve={async () => Promise.resolve()} isSubmitting={false} />,
  );
}

describe('PolymorphicApprovalCard', () => {
  it('renders generic approval payload labels without leaking translation keys', () => {
    renderCard({
      approval_id: 'approval-1',
      user_id: 'user-1',
      action_type: 'unknown',
      status: 'PENDING',
      severity: 'warning',
      payload: {},
    });

    expect(screen.getByText('toolApproval.payloadData')).toBeInTheDocument();
    expect(screen.getByText('toolApproval.commentsOptional')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('toolApproval.addCommentPlaceholder')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'toolApproval.approve' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'toolApproval.reject' })).toBeInTheDocument();
    expect(screen.queryByText('common.payloadData')).not.toBeInTheDocument();
  });

  it('does not show allow always for an approval that carries no standing rule', () => {
    renderCard({
      approval_id: 'approval-5',
      user_id: 'user-1',
      action_type: 'skill_draft',
      status: 'PENDING',
      severity: 'warning',
      payload: { content: '# draft' },
    });

    expect(screen.queryByRole('button', { name: 'toolApproval.allowAlways' })).not.toBeInTheDocument();
  });

  it('renders high-risk evaluate JS expression instead of action(ref)', () => {
    const expression = "document.querySelector('.pay').click()";
    renderCard({
      approval_id: 'approval-dom-eval',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      reason: 'Mutating JS evaluate',
      payload: {
        action_type: 'high_risk_dom_action',
        tool_name: 'browser_manage_tool',
        tool_input: { action: 'evaluate', expression },
        page_url: 'https://shop.example.com/checkout',
      },
    });

    expect(screen.getByText('toolApproval.highRiskDomAction')).toBeInTheDocument();
    expect(screen.getByText('toolApproval.jsExpression')).toBeInTheDocument();
    expect(screen.getByText(expression)).toBeInTheDocument();
    expect(screen.queryByText(/evaluate\(undefined\)/)).not.toBeInTheDocument();
  });

  it('renders high-risk click target element and action ref', () => {
    renderCard({
      approval_id: 'approval-dom-click',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      payload: {
        action_type: 'high_risk_dom_action',
        tool_name: 'browser_interact_tool',
        tool_input: { action: 'click', ref: 'e5', text: '' },
        element: { role: 'button', name: 'Delete Repository', ref: 'e5' },
        page_url: 'https://github.com/settings',
      },
    });

    expect(screen.getByText(/Delete Repository/)).toBeInTheDocument();
    expect(screen.getByText(/click\(e5\)/)).toBeInTheDocument();
  });

  it('renders action-only tool input when expression is absent', () => {
    renderCard({
      approval_id: 'approval-dom-action-only',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      payload: {
        tool_input: { action: 'click', ref: 'e2', text: 'hello' },
      },
    });

    expect(screen.getByText(/click\(e2, "hello"\)/)).toBeInTheDocument();
    expect(screen.queryByText('toolApproval.jsExpression')).not.toBeInTheDocument();
  });

  it('renders page URL for high-risk DOM approval', () => {
    renderCard({
      approval_id: 'approval-dom-page-url',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      payload: {
        tool_input: { action: 'evaluate', expression: 'document.title' },
        page_url: 'https://example.com/account',
      },
    });

    expect(screen.getByText('https://example.com/account')).toBeInTheDocument();
  });

  it('renders desktop app/window header and circled evidence screenshot for desktop surface', () => {
    renderCard({
      approval_id: 'approval-desktop-click',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      payload: {
        surface: 'desktop',
        tool_name: 'desktop_interact_tool',
        tool_input: { action: 'click', ref: 'ax-btn-1', text: '' },
        element: { role: 'button', name: 'Terminate Cluster', ref: 'ax-btn-1' },
        app_name: 'Terminal',
        window_title: 'prod — zsh',
        screenshot_base64: 'aGVsbG8=',
        screenshot_size: [640, 400],
        highlight_coordinate: [100, 60],
      },
    });

    expect(screen.getByText('Terminal — prod — zsh')).toBeInTheDocument();
    expect(screen.getByText('toolApproval.evidenceScreenshot')).toBeInTheDocument();
    const evidenceImage = screen.getByAltText('toolApproval.evidenceScreenshot');
    expect(evidenceImage).toBeInTheDocument();
    expect(evidenceImage.getAttribute('src')).toBe('data:image/jpeg;base64,aGVsbG8=');
    // Red ring anchored to the highlighted target (aria-hidden decorative overlay).
    const ring = evidenceImage.parentElement?.querySelector('div[aria-hidden="true"]');
    expect(ring).not.toBeNull();
    expect(ring?.className).toContain('border-destructive');
  });

  it('degrades gracefully when desktop evidence screenshot fields are absent', () => {
    renderCard({
      approval_id: 'approval-desktop-no-shot',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      payload: {
        surface: 'desktop',
        tool_input: { action: 'click', ref: 'ax-btn-2', text: '' },
        element: { role: 'button', name: 'Force Push Branch', ref: 'ax-btn-2' },
        app_name: 'Xcode',
        window_title: 'MyApp — main',
      },
    });

    expect(screen.getByText('Xcode — MyApp — main')).toBeInTheDocument();
    expect(screen.getByText(/Force Push Branch/)).toBeInTheDocument();
    expect(screen.queryByAltText('toolApproval.evidenceScreenshot')).not.toBeInTheDocument();
  });

  it('renders knowledge patch approval card with target type, content and rationale', () => {
    renderCard({
      approval_id: 'approval-knowledge-patch-1',
      user_id: 'user-1',
      action_type: 'knowledge_patch',
      status: 'PENDING',
      severity: 'info',
      reason: 'Session blind spot recommendation',
      payload: {
        title: 'Bastion SSH Setup',
        target_type: 'wiki',
        content: 'Bastion host is bastion.internal.org on port 2222',
        trigger_condition: 'Questions about bastion or SSH gateways',
        rationale: 'User asked repeatedly after query missed in conversation',
        confidence: 0.9,
        source_queries: ['How to connect to bastion?'],
      },
    });

    expect(screen.getByText('Bastion SSH Setup')).toBeInTheDocument();
    expect(screen.getByText('toolApproval.knowledgePatch.typeWiki')).toBeInTheDocument();
    expect(screen.getByText('Bastion host is bastion.internal.org on port 2222')).toBeInTheDocument();
    expect(screen.getByText('Questions about bastion or SSH gateways')).toBeInTheDocument();
    expect(screen.getByText('User asked repeatedly after query missed in conversation')).toBeInTheDocument();
    expect(screen.getByText('How to connect to bastion?')).toBeInTheDocument();
    expect(screen.getByText('90%')).toBeInTheDocument();
  });

  it('renders spend protection banner and forwards action_digest on approval', async () => {
    const onResolveMock = vi.fn().mockResolvedValue(undefined);
    const testDigest = 'abcd1234ef567890aabbccddeeff00112233445566778899aabbccddeeff0011';

    render(
      <PolymorphicApprovalCard
        approval={{
          approval_id: 'approval-spend-1',
          user_id: 'user-1',
          action_type: 'subagent_approval',
          status: 'PENDING',
          severity: 'warning',
          payload: {
            reviewConfigs: [
              {
                isSpend: true,
                spendAmount: 25.0,
                spendCurrency: 'USD',
                actionDigest: testDigest,
                hideAllowAlways: true,
              },
            ],
          },
        }}
        onResolve={onResolveMock}
        isSubmitting={false}
      />,
    );

    expect(screen.getByTestId('spend-protection-banner')).toBeInTheDocument();
    expect(screen.getByText('toolApproval.spendProtection.title')).toBeInTheDocument();
    expect(screen.getByText('toolApproval.spendProtection.actionBound')).toBeInTheDocument();
    expect(screen.getByText(/25.00 USD/)).toBeInTheDocument();
    // A subagent approval answers the pending calls once: the card offers no Allow Always, whatever the configs say.
    expect(screen.queryByText('toolApproval.allowAlways')).not.toBeInTheDocument();

    // Click Approve button
    const approveBtn = screen.getByRole('button', { name: 'toolApproval.approve' });
    approveBtn.click();

    expect(onResolveMock).toHaveBeenCalledWith(
      'approve',
      '',
      undefined,
      expect.objectContaining({
        action_digest: testDigest,
        actionDigest: testDigest,
      }),
    );
  });
});
