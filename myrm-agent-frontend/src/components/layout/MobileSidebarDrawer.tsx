'use client';

/**
 * [INPUT]
 * - ./ContentSidebar (POS: full-width chat list and workspace files on the Chat tab)
 * - ./MobileDrawerNav (POS: thumb-zone mode switcher and utility dock at drawer bottom)
 * - @/components/features/app-shell/BrandLogo, ./SidebarPanelIcon (POS: compact header when ContentSidebar is absent)
 *
 * [OUTPUT]
 * - MobileSidebarDrawer: single-column slide-out drawer for mobile viewports
 *
 * [POS]
 * Replaces the side-by-side NavBar + ContentSidebar split on narrow screens so history rows use the full drawer width.
 */

import { useRouter } from 'next/navigation';
import { useTranslations } from 'next-intl';
import { cn } from '@/lib/utils/classnameUtils';
import BrandLogo from '@/components/features/app-shell/BrandLogo';
import type { NavTab } from './NavBar';
import ContentSidebar from './ContentSidebar';
import { MobileDrawerNav } from './MobileDrawerNav';
import { SidebarPanelIcon } from './SidebarPanelIcon';

interface MobileSidebarDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  activeTab: NavTab;
  onTabChange: (tab: NavTab) => void;
  isSettingsPage: boolean;
  shouldShowContentSidebar: boolean;
  lastChatUrl: string | null;
  lastWorkUrl: string | null;
  lastProjectsUrl: string | null;
  currentPathname: string;
}

export function MobileSidebarDrawer({
  isOpen,
  onClose,
  activeTab,
  onTabChange,
  isSettingsPage,
  shouldShowContentSidebar,
  lastChatUrl,
  lastWorkUrl,
  lastProjectsUrl,
  currentPathname,
}: MobileSidebarDrawerProps) {
  const router = useRouter();
  const t = useTranslations('common');

  const handleHome = () => {
    router.push('/');
    onClose();
  };

  return (
    <>
      {isOpen && <div className="fixed inset-0 z-40 bg-black/45" onClick={onClose} role="presentation" />}
      <div
        aria-hidden={!isOpen}
        inert={!isOpen}
        className={cn(
          'fixed top-0 left-0 bottom-0 z-50 flex flex-col w-[min(86vw,340px)] bg-background border-r border-border shadow-xl overflow-hidden myrm-safe-top myrm-safe-bottom',
          'transform transition-transform duration-300 ease-out',
          isOpen ? 'translate-x-0' : '-translate-x-full',
        )}
      >
        <div className="flex flex-1 min-h-0 flex-col overflow-hidden">
          {shouldShowContentSidebar && isOpen ? (
            <ContentSidebar isCollapsed={false} onToggleCollapse={onClose} navbarWidth={0} isMobile />
          ) : isOpen ? (
            <>
              <div className="flex shrink-0 items-center justify-between border-b border-border/50 px-3 py-2.5">
                <button
                  type="button"
                  onClick={handleHome}
                  className="flex items-center gap-2 transition-opacity hover:opacity-80"
                >
                  <BrandLogo size={36} priority decorative className="h-7 w-7" />
                  <span className="text-base font-semibold brand-gradient-text">MyrmAgent</span>
                </button>
                <button
                  type="button"
                  onClick={onClose}
                  className="flex h-9 w-9 items-center justify-center rounded-lg text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                  aria-label={t('collapseMenu')}
                >
                  <SidebarPanelIcon />
                </button>
              </div>
              <div className="flex-1" />
            </>
          ) : null}
        </div>

        <MobileDrawerNav
          activeTab={activeTab}
          onTabChange={onTabChange}
          onClose={onClose}
          isSettingsPage={isSettingsPage}
          lastChatUrl={lastChatUrl}
          lastWorkUrl={lastWorkUrl}
          lastProjectsUrl={lastProjectsUrl}
          currentPathname={currentPathname}
        />
      </div>
    </>
  );
}
