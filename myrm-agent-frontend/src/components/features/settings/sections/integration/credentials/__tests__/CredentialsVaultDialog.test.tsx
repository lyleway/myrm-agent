import { fireEvent, render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { describe, expect, it, vi } from 'vitest';

import { CredentialsVaultDialog } from '../CredentialsVaultDialog';

vi.mock('use-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));

type Props = ComponentProps<typeof CredentialsVaultDialog>;

function buildProps(overrides: Partial<Props> = {}): Props {
  return {
    editingVaultCred: null,
    handleSaveVaultCredential: vi.fn(),
    setVaultDesc: vi.fn(),
    setVaultDesktopApp: vi.fn(),
    setVaultLabel: vi.fn(),
    setVaultModalOpen: vi.fn(),
    setVaultOrigin: vi.fn(),
    setVaultPassword: vi.fn(),
    setVaultTotp: vi.fn(),
    vaultDesc: '',
    vaultDesktopApp: '',
    vaultLabel: '',
    vaultModalOpen: true,
    vaultOrigin: '',
    vaultPassword: '',
    vaultTotp: '',
    ...overrides,
  };
}

describe('CredentialsVaultDialog: where a login may be filled', () => {
  it('shows the bound website and desktop app, and says a login bound to neither is never filled', () => {
    render(
      <CredentialsVaultDialog
        {...buildProps({ vaultOrigin: 'https://bank.example.com', vaultDesktopApp: 'com.bank.app' })}
      />,
    );

    expect(screen.getByLabelText('Bound website (Optional)')).toHaveValue('https://bank.example.com');
    expect(screen.getByLabelText('Bound desktop app (Optional)')).toHaveValue('com.bank.app');
    expect(screen.getByText(/bound to neither is never filled/)).toBeInTheDocument();
  });

  it('reports each edit to its own binding field', () => {
    const setVaultOrigin = vi.fn();
    const setVaultDesktopApp = vi.fn();
    render(<CredentialsVaultDialog {...buildProps({ setVaultOrigin, setVaultDesktopApp })} />);

    fireEvent.change(screen.getByLabelText('Bound website (Optional)'), {
      target: { value: 'https://login.example.com' },
    });
    fireEvent.change(screen.getByLabelText('Bound desktop app (Optional)'), { target: { value: 'com.login.app' } });

    expect(setVaultOrigin).toHaveBeenCalledWith('https://login.example.com');
    expect(setVaultDesktopApp).toHaveBeenCalledWith('com.login.app');
  });

  it('renders nothing while closed', () => {
    render(<CredentialsVaultDialog {...buildProps({ vaultModalOpen: false })} />);

    expect(screen.queryByLabelText('Bound website (Optional)')).not.toBeInTheDocument();
  });
});
