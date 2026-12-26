'use client';

/**
 * [INPUT]
 * - ./NavBar::NavTab (POS: three primary navigation modes)
 * - ./NavAccountMenu, ./NavMoreMenu (POS: account and secondary destinations)
 * - @/components/features/background-tasks/BackgroundTasksPanel (POS: running tasks drawer)
 * - @/components/features/notifications/NotificationBell (POS: notification center)
 * - @/hooks/shell/useNavBadges (POS: projects badge count and extension connection state)
 * - @/lib/deploy-mode::isRemoteGatewayActive (POS: optional remote gateway link)
 * - @/components/features/extension-slots::ExtensionSlot (POS: navbar.bottom.tools slot)
 *
 * [OUTPUT]
 * - MobileDrawerNav: single-column mobile drawer bottom navigation dock (mode switcher + utility bar)
 *
 * [POS]
 * Replaces the side-by-side 60px mobile icon rail inside MobileSidebarDrawer so the chat list gets full drawer width.
 */

import { memo, type ComponentType, useSyncExternalStore } from 'react';
import { useTranslations } from 'next-intl';
import Link from 'next/link';
import { Briefcase, FolderKanban, Plug, Settings } from 'lucide-react';
import { AiGenerativeIcon } from 'hugeicons-react';
import { cn } from '@/lib/utils/classnameUtils';
import { isRemoteGatewayActive } from '@/lib/deploy-mode';
import { useNavBadges } from '@/hooks/shell/useNavBadges';
import NotificationBell from '@/components/features/notifications/NotificationBell';
import BackgroundTasksPanel from '@/components/features/background-tasks/BackgroundTasksPanel';
import { IconTerminal } from '@/components/features/icons/PremiumIcons';
import { ExtensionSlot } from '@/components/features/extension-slots';
import type { NavTab } from './NavBar';
import { NavAccountMenu } from './NavAccountMenu';
import { NavMoreMenu } from './NavMoreMenu';

type NavIconComponent = ComponentType<{ size?: number; className?: string }>;

const DEFAULT_HREFS: Record<NavTab, string> = { chat: '/', work: '/work', projects: '/projects' };

const subscribeToNothing = () => () => {};

interface MobileDrawerNavProps {
  activeTab: NavTab;
  onTabChange: (tab: NavTab) => void;
  onClose: () => void;
  isSettingsPage: boolean;
  lastChatUrl: string | null;
  lastWorkUrl: string | null;
  lastProjectsUrl: string | null;
  currentPathname: string;
}

function MobileDrawerNavInner({
  activeTab,
  onTabChange,
  onClose,
  isSettingsPage,
  lastChatUrl,
  lastWorkUrl,
  lastProjectsUrl,
  currentPathname,
}: MobileDrawerNavProps) {
  const t = useTranslations();
  const tBackgroundTasks = useTranslations('backgroundTasks');
  const badges = useNavBadges();
  const projectsBadgeCount = badges.cronFailures + badges.pendingApprovals;
  const isOnSettingsPage = currentPathname.startsWith('/settings');

  const lastUrls: Record<NavTab, string | null> = {
    chat: lastChatUrl,
    work: lastWorkUrl,
    projects: lastProjectsUrl,
  };

  const navItems: { id: NavTab; icon: NavIconComponent; label: string }[] = [
    { id: 'chat', icon: AiGenerativeIcon, label: t('nav.chat') },
    { id: 'work', icon: Briefcase, label: t('nav.work') },
    { id: 'projects', icon: FolderKanban, label: t('nav.projects') },
  ];

  return (
    <nav
      data-theme-shell="nav"
      aria-label={t('nav.chat')}
      className="shrink-0 border-t border-border/50 bg-background px-3 pt-2.5 pb-3"
    >
      {/* Thumb-zone three-mode switcher */}
      <div className="grid grid-cols-3 gap-1 rounded-xl bg-muted/60 p-1">
        {navItems.map((item) => {
          const Icon = item.icon;
          // Settings is its own destination: the Chat tab stays unlit there even though a chat is the active tab.
          const isActive = item.id === 'chat' ? !isOnSettingsPage && activeTab === 'chat' : activeTab === item.id;
          const href = lastUrls[item.id] || DEFAULT_HREFS[item.id];

          return (
            <Link
              key={item.id}
              href={href}
              onClick={() => {
                onTabChange(item.id);
                if (item.id !== 'chat') {
                  onClose();
                }
              }}
              className={cn(
                'relative flex min-h-[40px] items-center justify-center gap-1.5 rounded-lg px-2 text-xs font-medium transition-colors duration-200',
                isActive
                  ? 'bg-background text-foreground shadow-2xs'
                  : 'text-muted-foreground hover:text-foreground',
              )}
              aria-current={isActive ? 'page' : undefined}
            >
              <Icon size={16} className="shrink-0" />
              <span className="truncate">{item.label}</span>
              {item.id === 'projects' && projectsBadgeCount > 0 && (
                <span className="absolute -top-1 -right-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-red-500 px-1 text-[10px] font-medium leading-none text-white ring-2 ring-background">
                  {projectsBadgeCount > 99 ? '99+' : projectsBadgeCount}
                </span>
              )}
            </Link>
          );
        })}
      </div>

      {/* Single-row utility footer */}
      <div className="flex items-center justify-between gap-1 pt-2">
        <NavAccountMenu currentPathname={currentPathname} onNavigate={onClose} side="top" align="start" />

        <div className="flex items-center gap-0.5">
          <NavMoreMenu
            currentPathname={currentPathname}
            extensionConnected={badges.extensionConnected}
            onNavigate={onClose}
            side="top"
            align="end"
          />
          <BackgroundTasksPanel
            side="top"
            align="end"
            onNavigate={onClose}
            trigger={
              <button
                type="button"
                className="flex h-10 w-10 items-center justify-center rounded-xl text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
                aria-label={tBackgroundTasks('title')}
              >
                <IconTerminal className="h-[18px] w-[18px]" />
              </button>
            }
          />
          <NotificationBell side="top" align="end" onNavigate={onClose} />
          {isRemoteGatewayActive() && (
            <Link
              href="/settings/system"
              onClick={onClose}
              className="inline-flex h-10 w-10 items-center justify-center rounded-xl text-indigo-400 transition-colors hover:bg-muted"
              aria-label={t('nav.remoteGateway')}
            >
              <Plug size={16} />
            </Link>
          )}
          <ExtensionSlot name="navbar.bottom.tools" className="flex items-center gap-0.5" />
          <Link
            href="/settings"
            onClick={onClose}
            className={cn(
              'flex h-10 w-10 items-center justify-center rounded-xl transition-colors duration-200',
              isSettingsPage
                ? 'bg-primary/10 text-primary'
                : 'text-muted-foreground hover:bg-muted hover:text-foreground',
            )}
            aria-label={t('userMenu.settings')}
            aria-current={isSettingsPage ? 'page' : undefined}
          >
            <Settings size={18} />
          </Link>
        </div>
      </div>
    </nav>
  );
}

export const MobileDrawerNav = memo<MobileDrawerNavProps>((props) => {
  const isClient = useSyncExternalStore(
    subscribeToNothing,
    () => true,
    () => false,
  );

  return isClient ? <MobileDrawerNavInner {...props} /> : null;
});

MobileDrawerNav.displayName = 'MobileDrawerNav';
