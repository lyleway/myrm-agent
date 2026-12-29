import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, BackHandler, Pressable, StyleSheet, Text, View } from 'react-native';
import { WebView as NativeWebView, type WebViewNavigation, type WebViewProps } from 'react-native-webview';
import { checkEntryUrl } from '../../../shared/client-core/entry-url';
import { colors } from '../theme';

interface WebViewHandle {
  goBack(): void;
}

// react-native-webview 14 declares a generic class with an `undefined` default prop type, which collapses JSX props to
// `never` under the TypeScript 7 JSX checker; the runtime component accepts the documented WebViewProps unchanged.
const WebView = NativeWebView as unknown as React.ComponentType<WebViewProps & React.RefAttributes<WebViewHandle>>;

interface WebViewScreenProps {
  readonly url: string;
  readonly onDisconnect: () => void;
}

export function WebViewScreen({ url, onDisconnect }: WebViewScreenProps): React.ReactElement {
  const webViewRef = useRef<WebViewHandle>(null);
  const [loading, setLoading] = useState(true);
  const [canGoBack, setCanGoBack] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const entry = checkEntryUrl(url);
  const hostLabel = entry.ok ? entry.host : 'server';

  useEffect(() => {
    const subscription = BackHandler.addEventListener('hardwareBackPress', () => {
      if (canGoBack && webViewRef.current) {
        webViewRef.current.goBack();
        return true;
      }
      return false;
    });
    return () => subscription.remove();
  }, [canGoBack]);

  const reload = useCallback(() => {
    setError(null);
    setLoading(true);
    setReloadKey((key) => key + 1);
  }, []);

  return (
    <View style={styles.root}>
      <View style={styles.header}>
        <View style={styles.headerText}>
          <Text style={styles.host} numberOfLines={1}>
            {hostLabel}
          </Text>
          <Text style={styles.status} numberOfLines={1}>
            {error ? 'Connection problem' : loading ? 'Loading…' : 'Connected'}
          </Text>
        </View>
        <Pressable style={styles.headerButton} onPress={reload} accessibilityLabel="Reload page">
          <Text style={styles.headerButtonText}>Reload</Text>
        </Pressable>
        <Pressable style={styles.headerButton} onPress={() => void onDisconnect()} accessibilityLabel="Change server">
          <Text style={styles.headerButtonText}>Change</Text>
        </Pressable>
      </View>

      <View style={styles.body}>
        <WebView
          key={reloadKey}
          ref={webViewRef}
          source={{ uri: url }}
          originWhitelist={['http://*', 'https://*']}
          javaScriptEnabled
          domStorageEnabled
          sharedCookiesEnabled
          allowsBackForwardNavigationGestures
          setSupportMultipleWindows={false}
          mixedContentMode="compatibility"
          style={styles.webview}
          onLoadStart={() => {
            setError(null);
            setLoading(true);
          }}
          onLoadEnd={() => setLoading(false)}
          onNavigationStateChange={(navigation: WebViewNavigation) => setCanGoBack(navigation.canGoBack)}
          onShouldStartLoadWithRequest={(request) => /^https?:\/\//i.test(request.url)}
          onError={(event) => {
            setLoading(false);
            setError(event.nativeEvent.description || 'The page could not be loaded.');
          }}
          onHttpError={(event) => {
            if (event.nativeEvent.statusCode >= 500) {
              setLoading(false);
              setError(`Server returned HTTP ${event.nativeEvent.statusCode}.`);
            }
          }}
        />

        {loading && !error ? (
          <View style={styles.centerOverlay} pointerEvents="none">
            <ActivityIndicator color={colors.foreground} size="large" />
          </View>
        ) : null}

        {error ? (
          <View style={styles.errorOverlay}>
            <Text style={styles.errorTitle}>Could not load {hostLabel}</Text>
            <Text style={styles.errorBody}>{error}</Text>
            <Pressable style={styles.retryButton} onPress={reload}>
              <Text style={styles.retryText}>Try again</Text>
            </Pressable>
          </View>
        ) : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.background },
  header: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingHorizontal: 16,
    paddingVertical: 10,
    borderBottomWidth: 1,
    borderBottomColor: colors.border,
    backgroundColor: colors.surface,
  },
  headerText: { flex: 1 },
  host: { color: colors.foreground, fontWeight: '700', fontSize: 14 },
  status: { color: colors.muted, fontSize: 11, marginTop: 2 },
  headerButton: {
    borderWidth: 1,
    borderColor: colors.border,
    borderRadius: 8,
    paddingHorizontal: 12,
    paddingVertical: 7,
  },
  headerButtonText: { color: colors.foreground, fontSize: 12, fontWeight: '600' },
  body: { flex: 1, backgroundColor: colors.background },
  webview: { flex: 1, backgroundColor: colors.background },
  centerOverlay: { position: 'absolute', top: 0, right: 0, bottom: 0, left: 0, alignItems: 'center', justifyContent: 'center' },
  errorOverlay: {
    position: 'absolute', top: 0, right: 0, bottom: 0, left: 0,
    backgroundColor: colors.background,
    alignItems: 'center',
    justifyContent: 'center',
    padding: 28,
    gap: 12,
  },
  errorTitle: { color: colors.foreground, fontSize: 18, fontWeight: '700', textAlign: 'center' },
  errorBody: { color: colors.muted, fontSize: 14, lineHeight: 20, textAlign: 'center' },
  retryButton: { backgroundColor: colors.accent, borderRadius: 10, paddingHorizontal: 22, paddingVertical: 11 },
  retryText: { color: colors.background, fontWeight: '700', fontSize: 14 },
});
