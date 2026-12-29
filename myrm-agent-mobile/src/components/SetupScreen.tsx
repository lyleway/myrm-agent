import React, { useCallback, useState } from 'react';
import {
  ActivityIndicator,
  Modal,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  View,
} from 'react-native';
import { CameraView, useCameraPermissions } from 'expo-camera';
import { ENTRY_URL_ERROR_MESSAGES, checkEntryUrl, resolveInitialEntry } from '../../../shared/client-core/entry-url';
import { colors } from '../theme';
import { PushSetupCard } from './PushSetupCard';

interface SetupScreenProps {
  readonly initialMessage?: string;
  readonly onConnect: (url: string) => Promise<void>;
}

export function SetupScreen({ initialMessage, onConnect }: SetupScreenProps): React.ReactElement {
  const [value, setValue] = useState('');
  const [error, setError] = useState<string | null>(initialMessage ?? null);
  const [connecting, setConnecting] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [permission, requestPermission] = useCameraPermissions();

  const connect = useCallback(
    async (raw: string) => {
      const target = raw.toLowerCase().startsWith('myrmagent:') ? resolveInitialEntry(null, raw) : checkEntryUrl(raw, { allowLoopback: false });
      if (!target || !target.ok) {
        const code = target && !target.ok ? target.error : 'invalid_url';
        setError(ENTRY_URL_ERROR_MESSAGES[code]);
        return;
      }
      setError(null);
      setConnecting(true);
      try {
        await onConnect(target.url);
      } finally {
        setConnecting(false);
      }
    },
    [onConnect],
  );

  const openScanner = useCallback(async () => {
    const result = permission?.granted ? permission : await requestPermission();
    if (!result.granted) {
      setError('Camera permission is required to scan the pairing QR code.');
      return;
    }
    setError(null);
    setScanning(true);
  }, [permission, requestPermission]);

  const handleBarcode = useCallback(
    (result: { data: string }) => {
      if (!scanning) {
        return;
      }
      setScanning(false);
      void connect(result.data);
    },
    [connect, scanning],
  );

  return (
    <ScrollView contentContainerStyle={styles.container} keyboardShouldPersistTaps="handled">
      <Text style={styles.title}>Connect to MyrmAgent</Text>
      <Text style={styles.subtitle}>
        Scan the pairing QR code from your desktop, or paste the LAN / tunnel / relay link. The same Vite SPA runs
        inside this shell, with the desktop pairing key kept in the address fragment.
      </Text>

      <TextInput
        style={styles.input}
        value={value}
        onChangeText={setValue}
        autoCapitalize="none"
        autoCorrect={false}
        keyboardType="url"
        placeholder="https://relay.example.com/mobile#pair=..."
        placeholderTextColor={colors.muted}
        editable={!connecting}
        accessibilityLabel="Pairing link or server address"
      />

      {error ? <Text style={styles.error}>{error}</Text> : null}

      <Pressable style={styles.primaryButton} onPress={() => void connect(value)} disabled={connecting || !value.trim()}>
        {connecting ? <ActivityIndicator color={colors.background} /> : <Text style={styles.primaryText}>Open</Text>}
      </Pressable>

      <Pressable style={styles.secondaryButton} onPress={() => void openScanner()} disabled={scanning || connecting}>
        <Text style={styles.secondaryText}>Scan QR code</Text>
      </Pressable>

      <PushSetupCard />

      <Modal visible={scanning} animationType="slide" onRequestClose={() => setScanning(false)}>
        <View style={styles.scanner}>
          <CameraView
            style={StyleSheet.absoluteFill}
            facing="back"
            barcodeScannerSettings={{ barcodeTypes: ['qr'] }}
            onBarcodeScanned={handleBarcode}
          />
          <View style={styles.scannerOverlay}>
            <Text style={styles.scannerHint}>Point the camera at the QR code shown on your desktop.</Text>
            <Pressable style={styles.secondaryButton} onPress={() => setScanning(false)}>
              <Text style={styles.secondaryText}>Cancel</Text>
            </Pressable>
          </View>
        </View>
      </Modal>
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  container: { padding: 24, gap: 14, backgroundColor: colors.background, flexGrow: 1 },
  title: { color: colors.foreground, fontSize: 28, fontWeight: '700', marginTop: 12 },
  subtitle: { color: colors.muted, fontSize: 14, lineHeight: 21 },
  input: {
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 10,
    color: colors.foreground,
    backgroundColor: colors.surface,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 15,
  },
  error: { color: colors.danger, fontSize: 13, lineHeight: 19 },
  primaryButton: {
    backgroundColor: colors.accent,
    borderRadius: 10,
    paddingVertical: 13,
    alignItems: 'center',
  },
  primaryText: { color: colors.background, fontWeight: '700', fontSize: 15 },
  secondaryButton: {
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 10,
    paddingVertical: 13,
    alignItems: 'center',
  },
  secondaryText: { color: colors.foreground, fontWeight: '600', fontSize: 15 },
  scanner: { flex: 1, backgroundColor: '#000000' },
  scannerOverlay: { flex: 1, justifyContent: 'flex-end', padding: 24, gap: 14, backgroundColor: 'transparent' },
  scannerHint: { color: colors.foreground, textAlign: 'center', fontSize: 14 },
});
