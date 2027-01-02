/**
 * [INPUT]
 * - locale and shellMessages from the SPA entry (POS: cookie/navigator locale and first-paint message bundles)
 * - @/components/layout/PageLayout (POS: 根 layout 客户端入口，shell-first)
 *
 * [OUTPUT]
 * - LocalizedProviders: locale/messages provider tree for the app shell.
 *
 * [POS]
 * Root i18n provider assembly. The entry resolves the locale and loads shell namespaces before mounting the router.
 */
import type { ReactNode } from 'react';
import { useMatches } from 'react-router-dom';

import type { Locale } from '@/i18n/config';
import ClientIntlProvider from '@/i18n/ClientIntlProvider';
import DocumentLang from '@/i18n/DocumentLang';
import type { Messages } from '@/i18n/locale-manifest';
import PageLayout from '@/components/layout/PageLayout';
import { TooltipProvider } from '@/components/primitives/tooltip';
import ThemeProvider from '@/components/features/theme/ThemeProvider';
import ThemeProfileProvider from '@/components/features/theme/ThemeProfileProvider';
import ToastServiceInitializer from '@/components/features/app-shell/toast-service-initializer';
import SettingsSyncInitializer from '@/components/features/app-shell/settings-sync-initializer';
import AuthInitializer from '@/components/features/app-shell/auth-initializer';
import GlobalEventsInitializer from '@/components/features/app-shell/global-events-initializer';
import SystemStatusBanner from '@/components/features/app-shell/SystemStatusBanner';
import { Toaster } from '@/components/primitives/sonner';
import { GlobalErrorBoundary } from '@/components/error-boundary/GlobalErrorBoundary';
import { QuarantineDialog } from '@/components/features/app-shell/QuarantineDialog';
import { VaultUnlockModal } from '@/components/features/app-shell/VaultUnlockModal';
import { ApprovalDrawer } from '@/components/approval/ApprovalDrawer';
import ApprovalDeepLinkInitializer from '@/components/features/app-shell/approval-deep-link-initializer';
import AppDialogHost from '@/components/features/app-shell/app-dialog-host';
import DeepLinkListener from '@/components/features/app-shell/deep-link-listener';
import ExternalLinkConfirmDialog from '@/components/features/app-shell/external-link-confirm-dialog';
import ExternalLinkInitializer from '@/components/features/app-shell/external-link-initializer';
import ImeKeyGuardInitializer from '@/components/features/app-shell/ime-key-guard-initializer';
import DeferredAppInitializers from '@/components/features/app-shell/deferred-app-initializers';
import { DesignerEyeOverlay } from '@/components/features/designer-eye';
import { DevPortsBar, DevPortSplitPreviewer } from '@/components/features/dev-ports';
import { SessionMapTrigger } from '@/components/features/session-map';
import { WorkbenchToggleTrigger, MultiTabWorkbench } from '@/components/features/workbench';

interface LocalizedProvidersProps {
  locale: Locale;
  shellMessages: Messages;
  children: ReactNode;
}

export function LocalizedProviders({ locale, shellMessages, children }: LocalizedProvidersProps) {
  const matches = useMatches();
  const needsDeferred = !matches.some(
    (match) => (match.handle as { localeChat?: boolean } | undefined)?.localeChat === true,
  );
  // 开发者工具（UI 检查器、端口面板）只在本地开发模式渲染，生产包对终端用户不可见
  const isDev = process.env.NODE_ENV !== 'production';

  return (
    <>
      <DocumentLang locale={locale} />
      <GlobalErrorBoundary>
        <ThemeProvider>
          <ThemeProfileProvider>
            <TooltipProvider delayDuration={300} skipDelayDuration={100}>
              <ClientIntlProvider locale={locale} shellMessages={shellMessages} needsDeferred={needsDeferred}>
                <ToastServiceInitializer />
                <AuthInitializer />
                <SettingsSyncInitializer />
                <GlobalEventsInitializer />
                <DeepLinkListener />
                <ExternalLinkInitializer />
                <ImeKeyGuardInitializer />
                <ExternalLinkConfirmDialog />
                <AppDialogHost />
                <SystemStatusBanner />
                <QuarantineDialog />
                <VaultUnlockModal />
                <ApprovalDeepLinkInitializer />
                <ApprovalDrawer />
                <DeferredAppInitializers />
                <PageLayout>{children}</PageLayout>
                {isDev && <DesignerEyeOverlay />}
                {isDev && <DevPortsBar />}
                {isDev && <DevPortSplitPreviewer />}
                <SessionMapTrigger />
                <WorkbenchToggleTrigger />
                <MultiTabWorkbench />
                <Toaster position="top-right" expand={true} richColors />
              </ClientIntlProvider>
            </TooltipProvider>
          </ThemeProfileProvider>
        </ThemeProvider>
      </GlobalErrorBoundary>
    </>
  );
}
