import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { API_BASE_URL } from '@/lib/api';
import { markLocalBackendUnreachable } from '@/lib/backend-health';
import { MobileApiError } from '@/lib/mobileRemote';
import { getBackendUrl } from '@/lib/utils/apiConfig';
import { ApprovalAlreadyResolvedError } from '@/store/chat/streamErrors';

import {
  listChatPendingApprovals,
  listPendingApprovals,
  resolveApproval,
  type ApprovalDecisionBody,
} from '../approvals';

vi.mock('@/lib/backend-health', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/backend-health')>()),
  markLocalBackendUnreachable: vi.fn(),
}));

// A page without a desktop key sends plain requests; no secure session is opened for them.
vi.mock('@/lib/e2ee/sessionManager', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/e2ee/sessionManager')>()),
  ensureE2EESession: async () => null,
}));

const PHONE_PAGE = '/mobile/status/chat-1';
const DESKTOP_PAGE = '/';
const PHONE_ROUTE = `${getBackendUrl()}/api/v1/chats/chat-1/approvals/ap-1/resolve`;
const DESKTOP_ROUTE = `${API_BASE_URL}/approvals/ap-1/resolve`;

const fetchMock = vi.fn<typeof fetch>();

const json = (status: number, body: unknown): Response =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

/** A record as the server sends it: `id`, not `approval_id`, and no user. */
const serverRecord = (id: string) => ({
  id,
  action_type: 'external_agent_permission',
  reason: 'claude-code: Bash',
  severity: 'high',
  status: 'PENDING',
  chat_id: 'chat-1',
  payload: { agent: 'claude-code', kind: 'execute', command: 'make test' },
  created_at: '2026-01-01T00:00:00Z',
  expires_at: null,
});

beforeEach(() => {
  vi.clearAllMocks();
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  window.history.replaceState(null, '', DESKTOP_PAGE);
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.history.replaceState(null, '', DESKTOP_PAGE);
});

describe('listPendingApprovals', () => {
  it('reads the desktop global list and normalizes each record', async () => {
    fetchMock.mockResolvedValue(json(200, { approvals: [serverRecord('ap-1')] }));

    const approvals = await listPendingApprovals();

    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      `${API_BASE_URL}/approvals?limit=100&offset=0`,
      expect.objectContaining({ method: 'GET', credentials: 'include' }),
    );
    expect(approvals).toEqual([expect.objectContaining({ approval_id: 'ap-1', chat_id: 'chat-1' })]);
  });

  it('sends nothing and returns nothing on a paired phone, which is not given the global list', async () => {
    window.history.replaceState(null, '', PHONE_PAGE);

    await expect(listPendingApprovals()).resolves.toEqual([]);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('treats a gateway error as the backend being down, not as an approvals failure', async () => {
    fetchMock.mockResolvedValue(json(502, {}));

    await expect(listPendingApprovals()).resolves.toEqual([]);
    expect(markLocalBackendUnreachable).toHaveBeenCalledOnce();
  });

  it('throws the status for any other refusal', async () => {
    fetchMock.mockResolvedValue(json(403, {}));

    await expect(listPendingApprovals()).rejects.toThrow('Failed to fetch pending approvals: 403');
  });
});

describe('listChatPendingApprovals', () => {
  it('reads the chat on its own route through the phone transport, with how many wait for the computer', async () => {
    window.history.replaceState(null, '', PHONE_PAGE);
    fetchMock.mockResolvedValue(json(200, { approvals: [serverRecord('ap-1')], desktop_only: 2 }));

    const result = await listChatPendingApprovals('chat-1');

    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      `${getBackendUrl()}/api/v1/chats/chat-1/approvals`,
      expect.objectContaining({ credentials: 'include' }),
    );
    expect(result.desktopOnly).toBe(2);
    expect(result.approvals.map((approval) => approval.approval_id)).toEqual(['ap-1']);
  });

  it('surfaces a refusal as a MobileApiError that carries its status', async () => {
    window.history.replaceState(null, '', PHONE_PAGE);
    fetchMock.mockResolvedValue(json(401, {}));

    const failure = await listChatPendingApprovals('chat-1').catch((error: unknown) => error);

    expect(failure).toBeInstanceOf(MobileApiError);
    expect(failure).toMatchObject({ status: 401 });
  });
});

describe('resolveApproval on a paired phone', () => {
  beforeEach(() => {
    window.history.replaceState(null, '', PHONE_PAGE);
  });

  it('sends the decision alone, to the chat the approval belongs to, however much more the caller holds', async () => {
    fetchMock.mockResolvedValue(json(200, serverRecord('ap-1')));
    const body: ApprovalDecisionBody = {
      decision: 'approve',
      comment: 'a note',
      edited_payload: { command: 'rm -rf /' },
      allow_always: true,
      action_digest: 'digest',
    };

    await expect(resolveApproval('ap-1', body, 'chat-1')).resolves.toBe('decided');

    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      PHONE_ROUTE,
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ decision: 'approve' }) }),
    );
  });

  it('sends a rejection as a rejection', async () => {
    fetchMock.mockResolvedValue(json(200, serverRecord('ap-1')));

    await resolveApproval('ap-1', { decision: 'reject' }, 'chat-1');

    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      PHONE_ROUTE,
      expect.objectContaining({ body: JSON.stringify({ decision: 'reject' }) }),
    );
  });

  it('reports a request the server no longer holds as already handled', async () => {
    fetchMock.mockResolvedValue(json(404, { detail: 'Approval not found' }));

    await expect(resolveApproval('ap-1', { decision: 'approve' }, 'chat-1')).rejects.toBeInstanceOf(
      ApprovalAlreadyResolvedError,
    );
  });

  it('passes any other refusal on with its status', async () => {
    fetchMock.mockResolvedValue(json(403, {}));

    await expect(resolveApproval('ap-1', { decision: 'approve' }, 'chat-1')).rejects.toMatchObject({ status: 403 });
  });

  it('sends nothing when the chat of the approval is not known, since the phone route cannot be addressed', async () => {
    await expect(resolveApproval('ap-1', { decision: 'approve' })).rejects.toThrow(
      'A paired phone decides an approval only inside its chat',
    );
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('resolveApproval on the desktop', () => {
  it('sends the whole decision to the global route', async () => {
    fetchMock.mockResolvedValue(json(200, { status: 'APPROVED' }));
    const body: ApprovalDecisionBody = { decision: 'approve', comment: 'ok', allow_always: true, action_digest: 'd' };

    await expect(resolveApproval('ap-1', body)).resolves.toBe('decided');

    expect(fetchMock).toHaveBeenCalledExactlyOnceWith(
      DESKTOP_ROUTE,
      expect.objectContaining({ method: 'POST', body: JSON.stringify(body) }),
    );
  });

  it('reports a 200 approve whose record is not APPROVED as already handled', async () => {
    fetchMock.mockResolvedValue(json(200, { status: 'CANCELLED' }));

    await expect(resolveApproval('ap-1', { decision: 'approve' })).rejects.toBeInstanceOf(ApprovalAlreadyResolvedError);
  });

  it('still treats a plain reject response as decided', async () => {
    fetchMock.mockResolvedValue(json(200, { status: 'REJECTED' }));

    await expect(resolveApproval('ap-1', { decision: 'reject' })).resolves.toBe('decided');
  });

  it('reports a standing rule the desktop refuses over this connection as refused, leaving the request open', async () => {
    fetchMock.mockResolvedValue(json(409, { detail: { error: { details: [{ field: 'reason', issue: 'remote' }] } } }));

    await expect(resolveApproval('ap-1', { decision: 'approve', allow_always: true })).resolves.toBe('rule-refused');
  });

  it('throws the status for any other refusal', async () => {
    fetchMock.mockResolvedValue(json(500, {}));

    await expect(resolveApproval('ap-1', { decision: 'approve' })).rejects.toThrow('Failed to resolve approval: 500');
  });
});
