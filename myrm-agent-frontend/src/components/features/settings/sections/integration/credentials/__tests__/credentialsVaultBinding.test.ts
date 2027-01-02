import { describe, expect, it } from 'vitest';
import { vaultBindingFields } from '../credentialsVaultBinding';

describe('vaultBindingFields', () => {
  it('sends the trimmed website and desktop app', () => {
    expect(vaultBindingFields('  https://bank.example.com ', ' com.bank.app ')).toEqual({
      origin: 'https://bank.example.com',
      desktop_app_id: 'com.bank.app',
    });
  });

  it('sends a blank field as null, so saving an edit clears that place', () => {
    expect(vaultBindingFields('   ', '')).toEqual({ origin: null, desktop_app_id: null });
  });
});
