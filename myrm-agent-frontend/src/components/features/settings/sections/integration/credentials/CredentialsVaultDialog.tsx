/**
 * [INPUT]
 * @/components/primitives/{button,dialog,input,label} (POS: form primitives)
 * ./useCredentialsSection (POS: vault form state and the save handler)
 *
 * [OUTPUT]
 * CredentialsVaultDialog: add or edit one vault credential, with the website and desktop app it is bound to.
 *
 * [POS]
 * Settings credentials tab. Opened from the vault panel; saving goes through handleSaveVaultCredential.
 */

import { useTranslations } from 'use-intl';
import { Button } from '@/components/primitives/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/primitives/dialog';
import { Input } from '@/components/primitives/input';
import { Label } from '@/components/primitives/label';
import type { CredentialsSectionState } from './useCredentialsSection';

type CredentialsVaultDialogProps = Pick<
  CredentialsSectionState,
  | 'editingVaultCred'
  | 'handleSaveVaultCredential'
  | 'setVaultDesc'
  | 'setVaultDesktopApp'
  | 'setVaultLabel'
  | 'setVaultModalOpen'
  | 'setVaultOrigin'
  | 'setVaultPassword'
  | 'setVaultTotp'
  | 'vaultDesc'
  | 'vaultDesktopApp'
  | 'vaultLabel'
  | 'vaultModalOpen'
  | 'vaultOrigin'
  | 'vaultPassword'
  | 'vaultTotp'
>;

const INPUT_CLASS = 'bg-muted border border-border text-foreground placeholder:text-muted-foreground';

export function CredentialsVaultDialog({
  editingVaultCred,
  handleSaveVaultCredential,
  setVaultDesc,
  setVaultDesktopApp,
  setVaultLabel,
  setVaultModalOpen,
  setVaultOrigin,
  setVaultPassword,
  setVaultTotp,
  vaultDesc,
  vaultDesktopApp,
  vaultLabel,
  vaultModalOpen,
  vaultOrigin,
  vaultPassword,
  vaultTotp,
}: CredentialsVaultDialogProps) {
  const t = useTranslations('settings.credentials');

  if (!vaultModalOpen) {
    return null;
  }

  return (
    <Dialog
      open={vaultModalOpen}
      onOpenChange={(open) => {
        if (!open) {
          setVaultModalOpen(false);
        }
      }}
    >
      <DialogContent className="sm:max-w-md bg-card border border-border">
        <DialogHeader>
          <DialogTitle className="text-foreground">
            {editingVaultCred ? t('vaultEditTitle') : t('vaultAddTitle')}
          </DialogTitle>
          <DialogDescription className="text-muted-foreground">{t('vaultDialogDesc')}</DialogDescription>
        </DialogHeader>

        <div className="space-y-4 py-4">
          <div className="space-y-2">
            <Label htmlFor="vaultLabel" className="text-foreground">
              {t('vaultLabelField')}
            </Label>
            <Input
              id="vaultLabel"
              type="text"
              placeholder={t('vaultLabelPlaceholder')}
              value={vaultLabel}
              onChange={(event) => setVaultLabel(event.target.value)}
              disabled={!!editingVaultCred}
              className={INPUT_CLASS}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="vaultPassword" className="text-foreground">
              {editingVaultCred ? t('vaultPasswordKeep') : t('vaultPasswordField')}
            </Label>
            <Input
              id="vaultPassword"
              type="password"
              placeholder={t('vaultPasswordPlaceholder')}
              value={vaultPassword}
              onChange={(event) => setVaultPassword(event.target.value)}
              className={INPUT_CLASS}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="vaultTotp" className="text-foreground">
              {editingVaultCred ? t('vaultTotpKeep') : t('vaultTotpField')}
            </Label>
            <Input
              id="vaultTotp"
              type="password"
              placeholder={t('vaultTotpPlaceholder')}
              value={vaultTotp}
              onChange={(event) => setVaultTotp(event.target.value)}
              className={INPUT_CLASS}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="vaultDesc" className="text-foreground">
              {t('vaultDescField')}
            </Label>
            <Input
              id="vaultDesc"
              type="text"
              placeholder={t('vaultDescPlaceholder')}
              value={vaultDesc}
              onChange={(event) => setVaultDesc(event.target.value)}
              className={INPUT_CLASS}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="vaultOrigin" className="text-foreground">
              {t('vaultOriginField')}
            </Label>
            <Input
              id="vaultOrigin"
              type="text"
              inputMode="url"
              autoCapitalize="none"
              spellCheck={false}
              placeholder={t('vaultOriginPlaceholder')}
              value={vaultOrigin}
              onChange={(event) => setVaultOrigin(event.target.value)}
              className={INPUT_CLASS}
            />
          </div>

          <div className="space-y-2">
            <Label htmlFor="vaultDesktopApp" className="text-foreground">
              {t('vaultDesktopAppField')}
            </Label>
            <Input
              id="vaultDesktopApp"
              type="text"
              autoCapitalize="none"
              spellCheck={false}
              placeholder={t('vaultDesktopAppPlaceholder')}
              value={vaultDesktopApp}
              onChange={(event) => setVaultDesktopApp(event.target.value)}
              className={INPUT_CLASS}
            />
            <p className="text-xs text-muted-foreground leading-relaxed">{t('vaultBindingHint')}</p>
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => setVaultModalOpen(false)}>
            {t('deleteCancel')}
          </Button>
          <Button onClick={() => void handleSaveVaultCredential()}>{t('vaultSave')}</Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
