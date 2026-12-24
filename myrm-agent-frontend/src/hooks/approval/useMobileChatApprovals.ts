'use client';

/**
 * [INPUT]
 * - react::useEffect, useState
 * - @/lib/mobileRemote::MobileApiError (POS: the status a refused phone request carries)
 * - @/services/approvals::listChatPendingApprovals, MOBILE_DECIDABLE_ACTION_TYPES (POS: the chat's pending approvals as a
 *   paired phone sees them, and the types a phone may decide)
 * - @/store/useApprovalStore::default, ApprovalPayload (POS: the drawer's queue and visibility)
 *
 * [OUTPUT]
 * - useMobileChatApprovals(chatId): keeps the drawer in step with the chat's pending approvals, reports what the phone
 *   cannot decide itself, and reopens a drawer the person hid while a request of the chat waits behind it
 *
 * [POS]
 * Phone-only sync of the approval drawer with one chat. A request the chat is waiting on opens the drawer; a card of
 * this chat that the list no longer carries (decided on the computer, or expired) closes. A hidden drawer stays hidden
 * under the sync, so the reopen action is the only way back to its requests.
 */

import { useEffect, useState } from 'react';

import { MobileApiError } from '@/lib/mobileRemote';
import { listChatPendingApprovals, MOBILE_DECIDABLE_ACTION_TYPES } from '@/services/approvals';
import useApprovalStore, { type ApprovalPayload } from '@/store/useApprovalStore';

/** How often a visible paired phone asks the desktop what its chat still waits on. */
const POLL_INTERVAL_MS = 10_000;

export interface MobileChatApprovalSync {
  /** Pending approvals of the chat that only the computer can decide. */
  desktopOnly: number;
  /** The desktop no longer accepts this phone's session; the polls go on, and the flag clears on the next answer. */
  sessionEnded: boolean;
  /** Requests of this chat the phone can decide, held by a drawer the person hid; zero while the drawer is shown. */
  waitingWhileHidden: number;
  /** Brings the drawer back over the chat; the only way to reach a request once the drawer is hidden. */
  reopenDrawer: () => void;
}

export function useMobileChatApprovals(chatId: string): MobileChatApprovalSync {
  const [desktopOnly, setDesktopOnly] = useState(0);
  const [sessionEnded, setSessionEnded] = useState(false);
  const waitingWhileHidden = useApprovalStore((state) => (state.isOpen ? 0 : countPhoneDecidable(state.queue, chatId)));
  const reopenDrawer = useApprovalStore((state) => state.showDrawer);

  useEffect(() => {
    // Per subscription: a pull belongs to the chat it started for, so switching chats never waits behind a stale one.
    const subscription = { active: true, inFlight: false };

    // A slow answer must not let a second pull stack behind it and race it to the drawer.
    const pull = async (): Promise<void> => {
      if (subscription.inFlight || document.visibilityState !== 'visible') {
        return;
      }
      subscription.inFlight = true;
      // The store replaces its queue on every change; an unchanged reference means no request came or went.
      const queueWhenAsked = useApprovalStore.getState().queue;
      try {
        const pending = await listChatPendingApprovals(chatId);
        if (!subscription.active) {
          return;
        }
        // A list fetched before the queue last changed may name a request decided meanwhile, or miss one that just
        // arrived; a stale list would reopen or withdraw the wrong card, so the next pull reconciles instead.
        if (useApprovalStore.getState().queue === queueWhenAsked) {
          syncDrawer(chatId, pending.approvals);
        }
        setDesktopOnly(pending.desktopOnly);
        setSessionEnded(false);
      } catch (error) {
        if (subscription.active && error instanceof MobileApiError && error.status === 401) {
          setSessionEnded(true);
        }
      } finally {
        subscription.inFlight = false;
      }
    };

    const pullWhenShown = () => {
      if (document.visibilityState === 'visible') {
        void pull();
      }
    };

    void pull();
    const timer = window.setInterval(() => void pull(), POLL_INTERVAL_MS);
    document.addEventListener('visibilitychange', pullWhenShown);
    return () => {
      subscription.active = false;
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', pullWhenShown);
    };
  }, [chatId]);

  return { desktopOnly, sessionEnded, waitingWhileHidden, reopenDrawer };
}

/** The drawer shows a phone only the requests it can decide, so only those count as waiting behind a hidden drawer. */
function countPhoneDecidable(queue: ApprovalPayload[], chatId: string): number {
  return queue.filter(
    (approval) => approval.chat_id === chatId && MOBILE_DECIDABLE_ACTION_TYPES.has(approval.action_type),
  ).length;
}

/** Opens the listed requests the drawer does not hold yet, and withdraws this chat's cards the list no longer carries. */
function syncDrawer(chatId: string, listed: ApprovalPayload[]): void {
  const store = useApprovalStore.getState();
  const queuedIds = new Set(store.queue.map((approval) => approval.approval_id));
  const listedIds = new Set(listed.map((approval) => approval.approval_id));
  for (const approval of listed) {
    if (!queuedIds.has(approval.approval_id)) {
      store.openApproval(approval);
    }
  }
  const settledIds = store.queue
    .filter((approval) => approval.chat_id === chatId && !listedIds.has(approval.approval_id))
    .map((approval) => approval.approval_id);
  store.withdrawApprovals(settledIds);
}
