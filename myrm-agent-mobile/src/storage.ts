import * as SecureStore from 'expo-secure-store';

const ENTRY_URL_KEY = 'myrm.mobile.entry-url';
const PUSH_TOKEN_KEY = 'myrm.mobile.expo-push-token';

export async function loadStoredEntry(): Promise<string | null> {
  try {
    return await SecureStore.getItemAsync(ENTRY_URL_KEY);
  } catch {
    return null;
  }
}

export async function saveStoredEntry(url: string): Promise<void> {
  try {
    await SecureStore.setItemAsync(ENTRY_URL_KEY, url);
  } catch {
    // The WebView still works for this session; the next launch asks for the link again.
  }
}

export async function clearStoredEntry(): Promise<void> {
  try {
    await SecureStore.deleteItemAsync(ENTRY_URL_KEY);
  } catch {
    // ignore
  }
}

export async function loadStoredPushToken(): Promise<string | null> {
  try {
    return await SecureStore.getItemAsync(PUSH_TOKEN_KEY);
  } catch {
    return null;
  }
}

export async function saveStoredPushToken(token: string): Promise<void> {
  try {
    await SecureStore.setItemAsync(PUSH_TOKEN_KEY, token);
  } catch {
    // ignore
  }
}
