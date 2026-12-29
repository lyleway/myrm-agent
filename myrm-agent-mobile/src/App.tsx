import React, { useCallback, useEffect, useState } from 'react';
import { ActivityIndicator, Linking, StyleSheet, View } from 'react-native';
import { StatusBar } from 'expo-status-bar';
import * as Notifications from 'expo-notifications';
import * as SplashScreen from 'expo-splash-screen';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { resolveInitialEntry } from '../../shared/client-core/entry-url';
import { SetupScreen } from './components/SetupScreen';
import { WebViewScreen } from './components/WebViewScreen';
import { configurePushChannelAsync } from './push';
import { clearStoredEntry, loadStoredEntry, saveStoredEntry } from './storage';
import { colors } from './theme';

void SplashScreen.preventAutoHideAsync().catch(() => undefined);

type ScreenState =
  | { readonly kind: 'boot' }
  | { readonly kind: 'setup'; readonly message?: string }
  | { readonly kind: 'web'; readonly url: string };

export default function App(): React.ReactElement {
  const [screen, setScreen] = useState<ScreenState>({ kind: 'boot' });

  const connect = useCallback(async (url: string) => {
    await saveStoredEntry(url);
    setScreen({ kind: 'web', url });
  }, []);

  const disconnect = useCallback(async () => {
    await clearStoredEntry();
    setScreen({ kind: 'setup' });
  }, []);

  useEffect(() => {
    let active = true;
    void (async () => {
      await configurePushChannelAsync().catch(() => undefined);
      const stored = await loadStoredEntry();
      const incoming = await Linking.getInitialURL();
      const resolved = resolveInitialEntry(stored, incoming);
      if (!active) {
        return;
      }
      setScreen(resolved && resolved.ok ? { kind: 'web', url: resolved.url } : { kind: 'setup' });
      await SplashScreen.hideAsync().catch(() => undefined);
    })();

    const subscription = Linking.addEventListener('url', ({ url }) => {
      const resolved = resolveInitialEntry(null, url);
      if (resolved && resolved.ok) {
        void connect(resolved.url);
      }
    });

    const notificationSubscription = Notifications.addNotificationResponseReceivedListener((response) => {
      const data = response.notification.request.content.data as { url?: unknown };
      if (typeof data.url !== 'string') {
        return;
      }
      const resolved = resolveInitialEntry(null, data.url);
      if (resolved && resolved.ok) {
        void connect(resolved.url);
      }
    });

    return () => {
      active = false;
      subscription.remove();
      notificationSubscription.remove();
    };
  }, [connect]);

  return (
    <SafeAreaProvider>
      <StatusBar style="light" />
      <SafeAreaView style={styles.root}>
        {screen.kind === 'boot' ? (
          <View style={styles.boot}>
            <ActivityIndicator color={colors.foreground} size="large" />
          </View>
        ) : screen.kind === 'setup' ? (
          <SetupScreen initialMessage={screen.message} onConnect={connect} />
        ) : (
          <WebViewScreen url={screen.url} onDisconnect={disconnect} />
        )}
      </SafeAreaView>
    </SafeAreaProvider>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.background },
  boot: { flex: 1, alignItems: 'center', justifyContent: 'center', backgroundColor: colors.background },
});
