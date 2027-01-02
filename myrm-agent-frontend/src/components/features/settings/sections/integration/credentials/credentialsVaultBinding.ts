/**
 * [INPUT]
 * @/services/credentials::VaultCredentialBinding (POS: the binding fields the vault API takes)
 *
 * [OUTPUT]
 * vaultBindingFields: the binding a vault form submits, where a blank field means unbound
 *
 * [POS]
 * Vault credential form helper. It only trims and clears; the server canonicalizes the origin and the app id.
 */

import type { VaultCredentialBinding } from '@/services/credentials';

export function vaultBindingFields(origin: string, desktopApp: string): VaultCredentialBinding {
  return {
    origin: origin.trim() || null,
    desktop_app_id: desktopApp.trim() || null,
  };
}
