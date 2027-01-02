/**
 * Credentials API service
 */

import { apiRequest } from '@/lib/api';

export interface CredentialFile {
  filename: string;
  size: number;
  expiry_status?: string;
  expiry_message?: string;
  remaining_days?: number;
}

export interface CredentialListResponse {
  files: CredentialFile[];
}

/**
 * List all credential files
 */
export async function listCredentials(): Promise<CredentialFile[]> {
  const response = await apiRequest<CredentialListResponse>('/credentials');
  return response.files;
}

/**
 * Delete credential file
 */
export async function deleteCredential(filename: string): Promise<void> {
  await apiRequest(`/credentials/${encodeURIComponent(filename)}`, {
    method: 'DELETE',
  });
}

/**
 * Where a login may be filled: a website origin and/or a desktop app id. null means that place is not bound.
 * The server canonicalizes both and refuses a value that could never match exactly.
 */
export interface VaultCredentialBinding {
  origin: string | null;
  desktop_app_id: string | null;
}

export interface VaultCredential extends VaultCredentialBinding {
  id: string;
  label: string;
  description?: string;
  has_password: boolean;
  has_totp_seed: boolean;
}

export interface VaultCredentialCreate extends Partial<VaultCredentialBinding> {
  label: string;
  password?: string;
  totp_seed?: string;
  description?: string;
}

/** A binding place left out of the update keeps its stored value; null clears it. */
export interface VaultCredentialUpdate extends Partial<VaultCredentialBinding> {
  password?: string;
  totp_seed?: string;
  description?: string;
}

/**
 * List all vault credentials
 */
export async function listVaultCredentials(): Promise<VaultCredential[]> {
  return await apiRequest<VaultCredential[]>('/security/vault-credentials');
}

/**
 * Create vault credential
 */
export async function createVaultCredential(data: VaultCredentialCreate): Promise<VaultCredential> {
  return await apiRequest<VaultCredential>('/security/vault-credentials', {
    method: 'POST',
    body: JSON.stringify(data),
  });
}

/**
 * Update vault credential
 */
export async function updateVaultCredential(label: string, data: VaultCredentialUpdate): Promise<VaultCredential> {
  return await apiRequest<VaultCredential>(`/security/vault-credentials/${encodeURIComponent(label)}`, {
    method: 'PUT',
    body: JSON.stringify(data),
  });
}

/**
 * Delete vault credential
 */
export async function deleteVaultCredential(label: string): Promise<void> {
  await apiRequest(`/security/vault-credentials/${encodeURIComponent(label)}`, {
    method: 'DELETE',
  });
}
