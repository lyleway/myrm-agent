import { describe, expect, it } from 'vitest';

import { normalizeApprovalPayload } from '@/store/useApprovalStore';

describe('normalizeApprovalPayload', () => {
  it('preserves flat semantic DOM HITL fields from SSE interrupt payload', () => {
    const expression = "document.querySelector('.pay').click()";
    const normalized = normalizeApprovalPayload({
      approval_id: 'appr-1',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      reason: 'Mutating JS evaluate',
      chat_id: 'chat-1',
      tool_name: 'browser_manage_tool',
      tool_input: { action: 'evaluate', expression },
      page_url: 'https://shop.example.com/checkout',
    });

    expect(normalized.action_type).toBe('high_risk_dom_action');
    expect(normalized.payload?.tool_input).toEqual({ action: 'evaluate', expression });
    expect(normalized.payload?.page_url).toBe('https://shop.example.com/checkout');
    expect(normalized.payload?.tool_name).toBe('browser_manage_tool');
  });

  it('preserves click element metadata from nested payload', () => {
    const normalized = normalizeApprovalPayload({
      approval_id: 'appr-2',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      payload: {
        tool_input: { action: 'click', ref: 'e5', text: '' },
        element: { role: 'button', name: 'Delete Repository', ref: 'e5' },
        page_url: 'https://github.com/settings',
      },
    });

    expect(normalized.payload?.element).toEqual({
      role: 'button',
      name: 'Delete Repository',
      ref: 'e5',
    });
    expect(normalized.payload?.tool_input).toEqual({ action: 'click', ref: 'e5', text: '' });
  });

  it('preserves flat element fields from SSE interrupt at top level', () => {
    const normalized = normalizeApprovalPayload({
      approval_id: 'appr-3',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      tool_name: 'browser_interact_tool',
      tool_input: { action: 'click', ref: 'e5', text: '' },
      element: { role: 'button', name: 'Pay Now', ref: 'e5' },
      page_url: 'https://shop.example.com/pay',
    });

    expect(normalized.payload?.element).toEqual({ role: 'button', name: 'Pay Now', ref: 'e5' });
    expect(normalized.payload?.page_url).toBe('https://shop.example.com/pay');
  });

  it('normalizes GET /approvals API record shape for drawer recovery', () => {
    const normalized = normalizeApprovalPayload({
      id: 'recovered-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'warning',
      reason: 'Mutating JS evaluate',
      chat_id: 'chat-recover',
      payload: {
        tool_name: 'browser_manage_tool',
        tool_input: { action: 'evaluate', expression: 'document.forms[0].submit()' },
        page_url: 'https://example.com/form',
      },
    });

    expect(normalized.approval_id).toBe('recovered-1');
    expect(normalized.payload?.tool_input?.expression).toBe('document.forms[0].submit()');
    expect(normalized.payload?.page_url).toBe('https://example.com/form');
  });

  it('preserves browser_takeover messageId from nested payload for recovery resume', () => {
    const normalized = normalizeApprovalPayload({
      approval_id: 'appr-takeover-1',
      user_id: 'user-1',
      action_type: 'browser_takeover',
      status: 'PENDING',
      severity: 'warning',
      reason: 'Complete login in Chrome',
      chat_id: 'chat-1',
      payload: {
        messageId: 'msg-stream-42',
        url: 'about:blank',
        is_managed: false,
      },
    });

    expect(normalized.payload?.messageId).toBe('msg-stream-42');
    expect(normalized.payload?.is_managed).toBe(false);
  });

  it('preserves desktop semantic gate evidence fields for the red-circle card', () => {
    const normalized = normalizeApprovalPayload({
      approval_id: 'appr-desktop-1',
      user_id: 'user-1',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      chat_id: 'chat-1',
      payload: {
        surface: 'desktop',
        tool_name: 'desktop_interact_tool',
        tool_input: { action: 'click', ref: 'ax-btn-1' },
        element: { role: 'button', name: 'Terminate Cluster', ref: 'ax-btn-1' },
        app_name: 'Terminal',
        window_title: 'prod — zsh',
        screenshot_base64: 'aGVsbG8=',
        screenshot_size: [640, 400],
        highlight_coordinate: [100, 60],
        reason: 'Destructive button click on desktop surface',
      },
    });

    expect(normalized.payload?.surface).toBe('desktop');
    expect(normalized.payload?.app_name).toBe('Terminal');
    expect(normalized.payload?.window_title).toBe('prod — zsh');
    expect(normalized.payload?.screenshot_base64).toBe('aGVsbG8=');
    expect(normalized.payload?.screenshot_size).toEqual([640, 400]);
    expect(normalized.payload?.highlight_coordinate).toEqual([100, 60]);
    expect(normalized.payload?.element).toEqual({
      role: 'button',
      name: 'Terminate Cluster',
      ref: 'ax-btn-1',
    });
  });

  it('drops malformed screenshot_size / highlight_coordinate tuples instead of rendering them', () => {
    const normalized = normalizeApprovalPayload({
      approval_id: 'appr-desktop-2',
      action_type: 'high_risk_dom_action',
      status: 'PENDING',
      severity: 'critical',
      payload: {
        surface: 'desktop',
        screenshot_base64: 'aGVsbG8=',
        screenshot_size: ['640', 400],
        highlight_coordinate: [100],
      },
    });

    expect(normalized.payload?.screenshot_base64).toBe('aGVsbG8=');
    expect(normalized.payload?.screenshot_size).toBeUndefined();
    expect(normalized.payload?.highlight_coordinate).toBeUndefined();
  });

  describe('an external agent permission request', () => {
    const request = {
      approval_id: 'appr-perm-1',
      user_id: 'user-1',
      action_type: 'external_agent_permission',
      status: 'PENDING',
      severity: 'high',
      chat_id: 'chat-1',
      payload: {
        agent: 'claude-code',
        tool_name: 'Bash',
        kind: 'execute',
        title: 'Bash',
        command: 'rm -rf build',
        tool_input: { command: 'rm -rf build' },
        paths: ['/work/build', '', 7, '/work/dist'],
        workspace: '/work',
      },
    };

    it('keeps what the person is asked to allow, for the card and for the batch risk check', () => {
      const normalized = normalizeApprovalPayload(request);

      expect(normalized.payload).toMatchObject({
        agent: 'claude-code',
        tool_name: 'Bash',
        kind: 'execute',
        title: 'Bash',
        command: 'rm -rf build',
        tool_input: { command: 'rm -rf build' },
        workspace: '/work',
      });
    });

    it('keeps only the paths that are text', () => {
      expect(normalizeApprovalPayload(request).payload?.paths).toEqual(['/work/build', '/work/dist']);
    });

    it('leaves out a path list that names nothing', () => {
      const normalized = normalizeApprovalPayload({ ...request, payload: { ...request.payload, paths: [] } });

      expect(normalized.payload?.paths).toBeUndefined();
    });

    it('keeps what the agent is working on when no chat shows it', () => {
      const normalized = normalizeApprovalPayload({
        ...request,
        payload: { ...request.payload, subject: 'Weekly digest' },
      });

      expect(normalized.payload?.subject).toBe('Weekly digest');
      expect(normalizeApprovalPayload(request).payload?.subject).toBeUndefined();
    });

    describe('the standing rule it offers', () => {
      const offered = (offer: unknown) =>
        normalizeApprovalPayload({ ...request, payload: { ...request.payload, rule_offer: offer } }).payload?.ruleOffer;

      it('reads the offer in camelCase', () => {
        expect(offered({ kind: 'execute', label: 'make test', ttl_seconds: 28800 })).toEqual({
          kind: 'execute',
          label: 'make test',
          ttlSeconds: 28800,
        });
        expect(offered({ kind: 'edit', label: '/work', ttl_seconds: 3600 })?.kind).toBe('edit');
      });

      it('has none when the request made none', () => {
        expect(normalizeApprovalPayload(request).payload?.ruleOffer).toBeUndefined();
      });

      it.each([
        ['a kind it does not know', { kind: 'delete', label: '/work', ttl_seconds: 60 }],
        ['no label', { kind: 'execute', ttl_seconds: 60 }],
        ['an empty label', { kind: 'execute', label: '', ttl_seconds: 60 }],
        ['no duration', { kind: 'execute', label: 'ls' }],
        ['a duration that is not a number', { kind: 'execute', label: 'ls', ttl_seconds: '60' }],
        ['a duration that is not positive', { kind: 'execute', label: 'ls', ttl_seconds: 0 }],
        ['something that is not an object', 'execute'],
      ])('offers nothing for %s', (_, offer) => {
        expect(offered(offer)).toBeUndefined();
      });
    });
  });
});
