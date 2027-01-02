import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { VaultCredential } from '@/services/credentials';

import { CredentialsVaultPanel } from '../CredentialsVaultPanel';

vi.mock('use-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));

const credential = (overrides: Partial<VaultCredential> = {}): VaultCredential => ({
  id: 'cred-1',
  label: 'github',
  has_password: true,
  has_totp_seed: false,
  origin: null,
  desktop_app_id: null,
  ...overrides,
});

function renderPanel(vaultCredentials: VaultCredential[]) {
  render(
    <CredentialsVaultPanel
      isVaultLoading={false}
      openVaultCreateModal={vi.fn()}
      openVaultEditModal={vi.fn()}
      setDeleteVaultTarget={vi.fn()}
      vaultCredentials={vaultCredentials}
    />,
  );
}

describe('CredentialsVaultPanel: where each login is bound', () => {
  it('names the website and desktop app a login is bound to', () => {
    renderPanel([credential({ origin: 'https://github.com', desktop_app_id: 'com.github.app' })]);

    expect(screen.getByText('https://github.com')).toBeInTheDocument();
    expect(screen.getByText('com.github.app')).toBeInTheDocument();
    expect(screen.queryByText('Unbound')).not.toBeInTheDocument();
  });

  it('marks a login bound to neither place as never filled', () => {
    renderPanel([credential()]);

    expect(screen.getByText('Unbound')).toBeInTheDocument();
    expect(screen.getByText('Save it again and bind its source before it is filled')).toBeInTheDocument();
  });
});
