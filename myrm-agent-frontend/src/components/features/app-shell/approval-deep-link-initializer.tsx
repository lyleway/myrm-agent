/**
 * [INPUT]
 * - @/lib/router::useMatches, usePathname, useRouter, useSearchParams (POS: active route match, query param and URL replacement)
 * - @/lib/mobileRemotePath::isMobileRemotePath (POS: paired-phone surface detection)
 * - @/hooks/approval/usePendingApprovalsRecovery::fetchPendingApprovals (POS: pending approvals list)
 * - @/store/useApprovalStore::default (POS: global approval drawer queue)
 *
 * [OUTPUT]
 * - ApprovalDeepLinkInitializer: global ?approval= entry that opens the matching pending approval drawer from desktop non-chat routes
 *
 * [POS]
 * Root-level deep-link initializer mounted with ApprovalDrawer. Claims ?approval= once on desktop pages that are not the
 * paired-phone surface, /auth/* or a :chatId chat route (which keeps handling its own deep link after messages load),
 * waits for the pending list to load successfully before stripping the query (so a 401/network failure preserves the
 * link for login/reload), then opens the matching approval in the global drawer.
 */

import { useEffect, useRef } from 'react';
import { fetchPendingApprovals } from '@/hooks/approval/usePendingApprovalsRecovery';
import { isMobileRemotePath } from '@/lib/mobileRemotePath';
import { useMatches, usePathname, useRouter, useSearchParams } from '@/lib/router';
import useApprovalStore from '@/store/useApprovalStore';

function addressWithoutApproval(pathname: string, searchParams: URLSearchParams): string {
  const next = new URLSearchParams(searchParams);
  next.delete('approval');
  const query = next.toString();
  const hash = typeof window !== 'undefined' ? window.location.hash : '';
  return `${pathname || '/'}${query ? `?${query}` : ''}${hash}`;
}

interface RouteMatchLike {
  handle?: unknown;
  params?: Record<string, string | undefined>;
}

export default function ApprovalDeepLinkInitializer() {
  const pathname = usePathname();
  const router = useRouter();
  const searchParams = useSearchParams();
  const matches = useMatches() as RouteMatchLike[];
  const approvalId = searchParams.get('approval');
  const appliedRef = useRef<string | null>(null);
  const isChatRoute = matches.some((match) => {
    const handle = match.handle as { localeChat?: boolean } | undefined;
    return handle?.localeChat === true && Boolean(match.params?.chatId);
  });
  const isAuthRoute = pathname === '/auth' || pathname.startsWith('/auth/');
  const ownsRoute = !isMobileRemotePath(pathname) && !isAuthRoute && !isChatRoute;

  useEffect(() => {
    if (!approvalId) {
      appliedRef.current = null;
      return;
    }
    if (!ownsRoute || appliedRef.current === approvalId) {
      return;
    }
    appliedRef.current = approvalId;
    void (async () => {
      try {
        const approvals = await fetchPendingApprovals();
        router.replace(addressWithoutApproval(pathname, searchParams), { scroll: false });
        const match = approvals.find((approval) => approval.approval_id === approvalId);
        if (match) {
          useApprovalStore.getState().openApproval(match);
        }
      } catch (error) {
        appliedRef.current = null;
        console.warn('Failed to load the pending approvals for the deep link', error);
      }
    })();
  }, [approvalId, ownsRoute, pathname, router, searchParams]);

  return null;
}
