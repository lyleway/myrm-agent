/**
 * [INPUT]
 * @/components/features/settings/sections/integration/credentials/* (POS: Credentials sub-panels and state hook)
 *
 * [OUTPUT]
 * CredentialsSection: Vault, file, and OAuth credential management UI.
 *
 * [POS]
 * Settings integration tab for credential files, vault secrets, and OAuth integrations.
 */

import { memo } from 'react';
import { useLocale, useTranslations } from 'use-intl';
import SettingsSection from '../../SettingsSection';
import { localizeReactNode } from '@/lib/utils/locale';
import { CredentialsDialogs } from './CredentialsDialogs';
import { CredentialsFilePanel } from './CredentialsFilePanel';
import { CredentialsOAuthPanel } from './CredentialsOAuthPanel';
import { CredentialsVaultDialog } from './CredentialsVaultDialog';
import { CredentialsVaultPanel } from './CredentialsVaultPanel';
import { SSHVaultPanel } from './SSHVaultPanel';
import { useCredentialsSection } from './useCredentialsSection';

const CredentialsSection = memo(() => {
  const t = useTranslations('settings.credentials');
  const locale = useLocale();
  const state = useCredentialsSection();

  return localizeReactNode(
    <SettingsSection title={t('title')} description={t('description')}>
      <div className="space-y-6">
        <CredentialsVaultPanel
          isVaultLoading={state.isVaultLoading}
          openVaultCreateModal={state.openVaultCreateModal}
          openVaultEditModal={state.openVaultEditModal}
          setDeleteVaultTarget={state.setDeleteVaultTarget}
          vaultCredentials={state.vaultCredentials}
        />
        <SSHVaultPanel />
        <CredentialsFilePanel
          credentials={state.credentials}
          isLoading={state.isLoading}
          setDeleteTarget={state.setDeleteTarget}
        />
      </div>

      <CredentialsOAuthPanel
        googleOauthPolling={state.googleOauthPolling}
        googleWorkspaceWriteEnabled={state.googleWorkspaceWriteEnabled}
        handleGoogleWorkspaceConnect={state.handleGoogleWorkspaceConnect}
        isOauthLoading={state.isOauthLoading}
        oauthCreds={state.oauthCreds}
        openConnectModal={state.openConnectModal}
        setDisconnectConfirmTarget={state.setDisconnectConfirmTarget}
      />

      <CredentialsDialogs
        closeConnectModal={state.closeConnectModal}
        connectModalTarget={state.connectModalTarget}
        deleteTarget={state.deleteTarget}
        deleteVaultTarget={state.deleteVaultTarget}
        disconnectConfirmTarget={state.disconnectConfirmTarget}
        googleOauthConfigured={state.googleOauthConfigured}
        googleOauthPolling={state.googleOauthPolling}
        handleConnectOauth={state.handleConnectOauth}
        handleDeleteConfirm={state.handleDeleteConfirm}
        handleDeleteVaultConfirm={state.handleDeleteVaultConfirm}
        handleDisconnectOauth={state.handleDisconnectOauth}
        handleGoogleWorkspaceConnect={state.handleGoogleWorkspaceConnect}
        handleXaiOAuthConnect={state.handleXaiOAuthConnect}
        scopeInput={state.scopeInput}
        setDeleteTarget={state.setDeleteTarget}
        setDeleteVaultTarget={state.setDeleteVaultTarget}
        setDisconnectConfirmTarget={state.setDisconnectConfirmTarget}
        setScopeInput={state.setScopeInput}
        setTokenInput={state.setTokenInput}
        setUserIdInput={state.setUserIdInput}
        tokenInput={state.tokenInput}
        userIdInput={state.userIdInput}
        xaiOauthPolling={state.xaiOauthPolling}
        xaiUserCode={state.xaiUserCode}
        xaiVerificationUrl={state.xaiVerificationUrl}
      />
      <CredentialsVaultDialog
        editingVaultCred={state.editingVaultCred}
        handleSaveVaultCredential={state.handleSaveVaultCredential}
        setVaultDesc={state.setVaultDesc}
        setVaultDesktopApp={state.setVaultDesktopApp}
        setVaultLabel={state.setVaultLabel}
        setVaultModalOpen={state.setVaultModalOpen}
        setVaultOrigin={state.setVaultOrigin}
        setVaultPassword={state.setVaultPassword}
        setVaultTotp={state.setVaultTotp}
        vaultDesc={state.vaultDesc}
        vaultDesktopApp={state.vaultDesktopApp}
        vaultLabel={state.vaultLabel}
        vaultModalOpen={state.vaultModalOpen}
        vaultOrigin={state.vaultOrigin}
        vaultPassword={state.vaultPassword}
        vaultTotp={state.vaultTotp}
      />
    </SettingsSection>,
    locale,
  );
});

CredentialsSection.displayName = 'CredentialsSection';

export default CredentialsSection;
