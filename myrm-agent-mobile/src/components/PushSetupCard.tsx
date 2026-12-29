import React, { useCallback, useState } from 'react';
import { Pressable, StyleSheet, Text, View } from 'react-native';
import { registerPushTokenAsync, type PushRegistrationResult } from '../push';
import { colors } from '../theme';

export function PushSetupCard(): React.ReactElement {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<PushRegistrationResult | null>(null);

  const register = useCallback(async () => {
    setBusy(true);
    try {
      setResult(await registerPushTokenAsync());
    } catch (error) {
      setResult({ ok: false, token: null, message: error instanceof Error ? error.message : 'Push registration failed.' });
    } finally {
      setBusy(false);
    }
  }, []);

  return (
    <View style={styles.card}>
      <Text style={styles.title}>Push channel</Text>
      <Text style={styles.body}>
        Prepares the native notification channel; Expo push tokens need the EAS project id and backend push sender
        credentials configured at build time.
      </Text>
      <Pressable style={styles.button} onPress={() => void register()} disabled={busy}>
        <Text style={styles.buttonText}>{busy ? 'Preparing…' : 'Enable push channel'}</Text>
      </Pressable>
      {result ? <Text style={result.ok ? styles.ok : styles.error}>{result.message}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  card: { marginTop: 16, borderWidth: 1, borderColor: colors.border, borderRadius: 12, padding: 16, gap: 10 },
  title: { color: colors.foreground, fontSize: 16, fontWeight: '700' },
  body: { color: colors.muted, fontSize: 12, lineHeight: 18 },
  button: { borderWidth: 1, borderColor: colors.border, borderRadius: 8, paddingVertical: 10, alignItems: 'center' },
  buttonText: { color: colors.foreground, fontSize: 13, fontWeight: '600' },
  ok: { color: colors.success, fontSize: 12, lineHeight: 18 },
  error: { color: colors.danger, fontSize: 12, lineHeight: 18 },
});
