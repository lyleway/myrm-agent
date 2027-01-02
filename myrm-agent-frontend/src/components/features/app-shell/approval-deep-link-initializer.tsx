/**
 * [INPUT]
 * - @/lib/router::usePathname, useRouter, useSearchParams (POS: query param and URL replacement)
 * - @/hooks/approval/usePendingApprovalsRecovery::fetchPendingApprovals (POS: pending approvals list)
 * - @/store/useApprovalStore::default (POS: global approval drawer queue)
 *
 * [OUTPUT]
 * - ApprovalDeepLinkInitializer: global ?approval= entry that opens the matching pending approval drawer from any route
 *
 * [POS]
 * Root-level deep-link initializer mounted with ApprovalDrawer. Claims ?approval= once, removes it from the address,
 * looks up that pending approval and opens it in the global drawer, so task approvals reach the drawer without depending
 * on a chat page or the /projects workspace.
 */

import { useEffect, useRef } from 'react';
import { fetchPendingApprovals } from '@/hooks/approval/usePendingApprovalsRecovery';
import { usePathname, useRouter, useSearchParams } from '@/lib/router';
import useApprovalStore from '@/store/useApprovalStore';

function addressWithoutApproval(pathname: string, searchParams: URLSearchParams): string {
  const next = new URLSearchParams(searchParams);
  next.delete('approval');
  const query = next.toString();
  const hash = typeof window !== 'undefined' ? window.location.hash : '';
  return `${pathname || '/'}${query ? `?${query}` : ''}${hash}`;
}

export default function ApprovalDeepLinkInitializer() {
  const pathname = usePathname();
  const router = useRouter();
  const searchParams = useSearchParams();
  const approvalId = searchParams.get('approval');
  const appliedRef = useRef<string | null>(null);

  useEffect(() => {
    if (!approvalId) {
      appliedRef.current = null;
      return;
    }
    if (appliedRef.current === approvalId) {
      return;
    }
    appliedRef.current = approvalId;
    router.replace(addressWithoutApproval(pathname, searchParams), { scroll: false });
    void (async () => {
      const approvals = await fetchPendingApprovals().catch((error: unknown) => {
        console.warn('Failed to load the pending approvals for the deep link', error);
        return [];
      });
      const match = approvals.find((approval) => approval.approval_id === approvalId);
      if (match) {
        useApprovalStore.getState().openApproval(match);
      }
    })();
  }, [approvalId, pathname, router, searchParams]);

  return null;
}
