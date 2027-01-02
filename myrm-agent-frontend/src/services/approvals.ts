/**
 * [INPUT]
 * - @/lib/api::API_BASE_URL (POS: the desktop API base)
 * - @/lib/backend-health::markLocalBackendUnreachable (POS: marks the local backend as down when the dev proxy answers 5xx)
 * - @/lib/mobileRemote::isMobileRemoteSurface, mobileApiRequest, mobileRemotePost, MobileApiError (POS: the paired-phone transport and its status-carrying error)
 * - @/lib/approval/externalAgentPermission::isRemoteRuleRefusal (POS: recognises a 409 that refuses a standing rule from this connection)
 * - @/lib/approval/approvalDecision::ToolApprovalResolveExtra (POS: the grant and guidance fields of a decision)
 * - @/store/useApprovalStore::normalizeApprovalPayload, ApprovalPayload (POS: the approval record as the drawer holds it)
 * - @/store/chat/streamErrors::ApprovalAlreadyResolvedError (POS: a decision that found the request already settled, or a
 *   stale task approval returned as TIMEOUT/CANCELLED instead of APPROVED)
 *
 * [OUTPUT]
 * - MOBILE_DECIDABLE_ACTION_TYPES: the approval types a paired phone may decide (the server's MOBILE_RESOLVABLE_ACTION_TYPES)
 * - ApprovalDecisionBody: one decision, as the desktop route takes it
 * - listPendingApprovals: the desktop's global pending list; empty on a paired phone, which is not given it
 * - listChatPendingApprovals: one chat's pending approvals as its paired phone sees them, with how many more wait for the computer
 * - resolveApproval: decides one approval and reports whether it was decided or refused for this connection
 *
 * [POS]
 * Approval traffic of the drawer and its recovery, split by surface. On the desktop it talks to the global approvals
 * routes and rejects a 200 response that did not actually approve the request (status APPROVED) as already handled. On
 * a paired phone it only talks to the chat's own routes, and it sends the decision alone: the phone route refuses any
 * note, edit or standing rule, so the desktop body must never reach it.
 */

import { API_BASE_URL } from '@/lib/api';
import { markLocalBackendUnreachable } from '@/lib/backend-health';
import type { ToolApprovalResolveExtra } from '@/lib/approval/approvalDecision';
import { isRemoteRuleRefusal } from '@/lib/approval/externalAgentPermission';
import { isMobileRemoteSurface } from '@/lib/mobileRemotePath';
import { MobileApiError } from '@/lib/mobileRemoteError';
import { normalizeApprovalPayload, type ApprovalPayload } from '@/store/useApprovalStore';
import { ApprovalAlreadyResolvedError } from '@/store/chat/streamErrors';

export const MOBILE_DECIDABLE_ACTION_TYPES: ReadonlySet<string> = new Set(['external_agent_permission']);

const DESKTOP_FETCH_LIMIT = 100;

export interface ApprovalDecisionBody {
  decision: 'approve' | 'reject';
  comment?: string;
  edited_payload?: Record<string, unknown>;
  allow_always?: ToolApprovalResolveExtra['allow_always'];
  action_digest?: string;
}

export interface ChatPendingApprovals {
  approvals: ApprovalPayload[];
  /** Pending approvals of the chat that only the computer can decide. */
  desktopOnly: number;
}

interface DesktopListResponse {
  approvals?: Record<string, unknown>[];
}

interface ChatListResponse {
  approvals: Record<string, unknown>[];
  desktop_only: number;
}

/**
 * The desktop's global list. A paired phone is not given the global list, so on a phone this sends nothing and
 * returns nothing; the phone reads its own chat with `listChatPendingApprovals`.
 */
export async function listPendingApprovals(): Promise<ApprovalPayload[]> {
  if (isMobileRemoteSurface()) {
    return [];
  }
  const response = await fetch(`${API_BASE_URL}/approvals?limit=${DESKTOP_FETCH_LIMIT}&offset=0`, {
    method: 'GET',
    credentials: 'include',
  });
  // A local reverse proxy returns 5xx when the backend is down (ECONNREFUSED), not an approvals API error.
  if (response.status >= 500) {
    markLocalBackendUnreachable();
    return [];
  }
  if (!response.ok) {
    throw new Error(`Failed to fetch pending approvals: ${response.status}`);
  }
  const json = (await response.json()) as DesktopListResponse;
  const records = Array.isArray(json.approvals) ? json.approvals : [];
  return records.map((record) => normalizeApprovalPayload(record));
}

export async function listChatPendingApprovals(chatId: string): Promise<ChatPendingApprovals> {
  const { mobileApiRequest } = await import('@/lib/mobileRemote');
  const list = await mobileApiRequest<ChatListResponse>(`/api/v1/chats/${chatId}/approvals`);
  return {
    approvals: list.approvals.map((record) => normalizeApprovalPayload(record)),
    desktopOnly: list.desktop_only,
  };
}

/**
 * Decides one approval. `chatId` is the approval's own chat and is required on a paired phone. A 404 from the phone
 * route means the request was settled elsewhere (or was never the phone's to decide): the caller treats it as already
 * handled, the same as a resume that found the interrupt answered.
 */
export async function resolveApproval(
  approvalId: string,
  body: ApprovalDecisionBody,
  chatId?: string,
): Promise<'decided' | 'rule-refused'> {
  if (isMobileRemoteSurface()) {
    if (!chatId) {
      throw new Error('A paired phone decides an approval only inside its chat');
    }
    const { mobileRemotePost } = await import('@/lib/mobileRemote');
    try {
      await mobileRemotePost(`/api/v1/chats/${chatId}/approvals/${approvalId}/resolve`, { decision: body.decision });
    } catch (error) {
      if (error instanceof MobileApiError && error.status === 404) {
        throw new ApprovalAlreadyResolvedError();
      }
      throw error;
    }
    return 'decided';
  }

  const response = await fetch(`${API_BASE_URL}/approvals/${approvalId}/resolve`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify(body),
  });
  if (response.ok) {
    if (body.decision === 'approve') {
      const record = (await response.json().catch(() => null)) as { status?: unknown } | null;
      if (record?.status !== 'APPROVED') {
        // The registry refused a stale/expired task approval; surface it as already handled, not as decided.
        throw new ApprovalAlreadyResolvedError();
      }
    }
    return 'decided';
  }
  if (await isRemoteRuleRefusal(response)) {
    return 'rule-refused';
  }
  throw new Error(`Failed to resolve approval: ${response.status}`);
}
