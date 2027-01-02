import { useTranslations } from 'use-intl';
import { IconAlertCircle } from '@/components/features/icons/PremiumIcons';
import { ConfirmDialog } from '@/components/features/app-shell/confirm-dialog';
import { Button } from '@/components/primitives/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/primitives/dialog';
import { Label } from '@/components/primitives/label';
import { Input } from '@/components/primitives/input';
import type { CredentialsSectionState } from './useCredentialsSection';

type CredentialsDialogsProps = Pick<
  CredentialsSectionState,
  | 'closeConnectModal'
  | 'connectModalTarget'
  | 'deleteTarget'
  | 'deleteVaultTarget'
  | 'disconnectConfirmTarget'
  | 'googleOauthConfigured'
  | 'googleOauthPolling'
  | 'handleConnectOauth'
  | 'handleDeleteConfirm'
  | 'handleDeleteVaultConfirm'
  | 'handleDisconnectOauth'
  | 'handleGoogleWorkspaceConnect'
  | 'handleXaiOAuthConnect'
  | 'scopeInput'
  | 'setDeleteTarget'
  | 'setDeleteVaultTarget'
  | 'setDisconnectConfirmTarget'
  | 'setScopeInput'
  | 'setTokenInput'
  | 'setUserIdInput'
  | 'tokenInput'
  | 'userIdInput'
  | 'xaiOauthPolling'
  | 'xaiUserCode'
  | 'xaiVerificationUrl'
>;

export function CredentialsDialogs({
  closeConnectModal,
  connectModalTarget,
  deleteTarget,
  deleteVaultTarget,
  disconnectConfirmTarget,
  googleOauthConfigured,
  googleOauthPolling,
  handleConnectOauth,
  handleDeleteConfirm,
  handleDeleteVaultConfirm,
  handleDisconnectOauth,
  handleGoogleWorkspaceConnect,
  handleXaiOAuthConnect,
  scopeInput,
  setDeleteTarget,
  setDeleteVaultTarget,
  setDisconnectConfirmTarget,
  setScopeInput,
  setTokenInput,
  setUserIdInput,
  tokenInput,
  userIdInput,
  xaiOauthPolling,
  xaiUserCode,
  xaiVerificationUrl,
}: CredentialsDialogsProps) {
  const t = useTranslations('settings.credentials');

  return (
    <>
      <ConfirmDialog
        open={!!deleteTarget}
        onOpenChange={(open) => {
          if (!open) {
            setDeleteTarget(null);
          }
        }}
        title={t('deleteConfirmTitle')}
        description={t('deleteConfirmDesc')}
        confirmText={t('deleteConfirmBtn')}
        cancelText={t('deleteCancel')}
        variant="destructive"
        onConfirm={handleDeleteConfirm}
      />

      <ConfirmDialog
        open={!!deleteVaultTarget}
        onOpenChange={(open) => {
          if (!open) {
            setDeleteVaultTarget(null);
          }
        }}
        title={t('vaultDeleteTitle')}
        description={t('vaultDeleteDesc', { label: deleteVaultTarget ?? '' })}
        confirmText={t('deleteConfirmBtn')}
        cancelText={t('deleteCancel')}
        variant="destructive"
        onConfirm={handleDeleteVaultConfirm}
      />

      {disconnectConfirmTarget && (
        <Dialog
          open={!!disconnectConfirmTarget}
          onOpenChange={(open) => {
            if (!open) {
              setDisconnectConfirmTarget(null);
            }
          }}
        >
          <DialogContent className="sm:max-w-md bg-card border border-border">
            <DialogHeader>
              <DialogTitle className="text-foreground">
                {t('disconnectConfirmTitle', { name: disconnectConfirmTarget.name })}
              </DialogTitle>
              <DialogDescription className="text-muted-foreground">
                {t('disconnectConfirmDesc', { name: disconnectConfirmTarget.name })}
              </DialogDescription>
            </DialogHeader>

            <DialogFooter>
              <Button variant="outline" onClick={() => setDisconnectConfirmTarget(null)}>
                {t('deleteCancel')}
              </Button>
              <Button variant="destructive" onClick={() => void handleDisconnectOauth()}>
                {t('disconnect')}
              </Button>
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}

      {connectModalTarget && (
        <Dialog
          open={!!connectModalTarget}
          onOpenChange={(open) => {
            if (!open) {
              closeConnectModal();
            }
          }}
        >
          <DialogContent className="sm:max-w-md bg-card border border-border">
            <DialogHeader>
              <DialogTitle className="text-foreground">
                {t('connectTitle', { name: connectModalTarget.name })}
              </DialogTitle>
              <DialogDescription className="text-muted-foreground">
                {t('connectDesc', { name: connectModalTarget.name })}
              </DialogDescription>
            </DialogHeader>

            <div className="space-y-4 py-4">
              {connectModalTarget.oauthFlow === 'google_workspace' ? (
                <>
                  <p className="text-sm text-muted-foreground leading-relaxed">{t('googleOauthConnectDesc')}</p>
                  {googleOauthConfigured === false && (
                    <div className="flex items-start gap-2.5 p-3 rounded-lg border border-amber-500/30 bg-amber-500/5 text-xs text-amber-700 dark:text-amber-400">
                      <IconAlertCircle className="w-4 h-4 flex-shrink-0 mt-0.5" />
                      <span>{t('googleOauthNotConfigured')}</span>
                    </div>
                  )}
                  {googleOauthPolling && <p className="text-xs text-muted-foreground">{t('googleOauthPolling')}</p>}
                </>
              ) : connectModalTarget.oauthFlow === 'xai_device_code' ? (
                <>
                  <p className="text-sm text-muted-foreground leading-relaxed">{t('xaiOauthConnectDesc')}</p>
                  {xaiOauthPolling && xaiUserCode && (
                    <div className="p-4 rounded-lg border border-primary/30 bg-primary/5 space-y-2">
                      <p className="flex items-baseline gap-2 text-sm font-medium text-foreground">
                        {t('xaiOauthCode')}
                        <span className="font-mono text-lg tracking-widest text-primary">{xaiUserCode}</span>
                      </p>
                      <p className="text-xs text-muted-foreground">{t('xaiOauthCodeHint')}</p>
                      {xaiVerificationUrl && (
                        <a
                          href={xaiVerificationUrl}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="text-xs text-primary underline"
                        >
                          {t('xaiOauthReopen')}
                        </a>
                      )}
                    </div>
                  )}
                </>
              ) : (
                <>
                  <div className="space-y-2">
                    <Label htmlFor="token" className="text-foreground">
                      {t('tokenLabel')}
                    </Label>
                    <Input
                      id="token"
                      type="password"
                      placeholder={t('tokenPlaceholder')}
                      value={tokenInput}
                      onChange={(event) => setTokenInput(event.target.value)}
                      className="bg-muted border border-border text-foreground placeholder:text-muted-foreground focus:ring-primary focus:border-primary"
                    />
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="userId" className="text-foreground">
                      {t('userIdLabel')}
                    </Label>
                    <Input
                      id="userId"
                      type="text"
                      placeholder={t('userIdPlaceholder')}
                      value={userIdInput}
                      onChange={(event) => setUserIdInput(event.target.value)}
                      className="bg-muted border border-border text-foreground placeholder:text-muted-foreground"
                    />
                  </div>

                  <div className="space-y-2">
                    <Label htmlFor="scope" className="text-foreground">
                      {t('scopeLabel')}
                    </Label>
                    <Input
                      id="scope"
                      type="text"
                      placeholder={t('scopePlaceholder')}
                      value={scopeInput}
                      onChange={(event) => setScopeInput(event.target.value)}
                      className="bg-muted border border-border text-foreground placeholder:text-muted-foreground"
                    />
                  </div>
                </>
              )}
            </div>

            <DialogFooter>
              <Button variant="outline" onClick={closeConnectModal}>
                {t('deleteCancel')}
              </Button>
              {connectModalTarget.oauthFlow === 'google_workspace' ? (
                <Button
                  onClick={() => void handleGoogleWorkspaceConnect('readonly')}
                  disabled={googleOauthPolling || googleOauthConfigured === false}
                >
                  {googleOauthPolling ? t('googleOauthPolling') : t('googleOauthConnectBtn')}
                </Button>
              ) : connectModalTarget.oauthFlow === 'xai_device_code' ? (
                <Button onClick={() => void handleXaiOAuthConnect()} disabled={xaiOauthPolling}>
                  {xaiOauthPolling ? t('xaiOauthWaiting') : t('xaiOauthConnectBtn')}
                </Button>
              ) : (
                <Button onClick={() => void handleConnectOauth()}>{t('saveBtn')}</Button>
              )}
            </DialogFooter>
          </DialogContent>
        </Dialog>
      )}
    </>
  );
}
