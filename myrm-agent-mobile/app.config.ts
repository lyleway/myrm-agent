import type { ConfigContext, ExpoConfig } from 'expo/config';

const VERSION = process.env.MYRM_MOBILE_VERSION?.trim() || '0.1.0';
const EAS_PROJECT_ID = process.env.EAS_PROJECT_ID?.trim() || '';
const PUSH_CHANNEL_ID = 'myrm-default';

export default ({ config }: ConfigContext): ExpoConfig => ({
  ...config,
  name: 'MyrmAgent',
  slug: 'myrm-agent-mobile',
  scheme: 'myrmagent',
  version: VERSION,
  orientation: 'default',
  userInterfaceStyle: 'dark',
  backgroundColor: '#0a0a0a',
  icon: './assets/icon.png',
  assetBundlePatterns: ['**/*'],
  ios: {
    supportsTablet: true,
    bundleIdentifier: 'com.myrmagent.mobile',
    buildNumber: '1',
    infoPlist: {
      NSCameraUsageDescription: 'Scan the pairing QR code shown on your desktop to connect this phone.',
      NSAppTransportSecurity: {
        NSAllowsLocalNetworking: true,
        NSAllowsArbitraryLoads: true,
      },
      UIBackgroundModes: ['remote-notification'],
    },
  },
  android: {
    package: 'com.myrmagent.mobile',
    versionCode: 1,
    adaptiveIcon: {
      foregroundImage: './assets/adaptive-icon.png',
      backgroundColor: '#0a0a0a',
    },
    softwareKeyboardLayoutMode: 'resize',
  },
  plugins: [
    ['expo-build-properties', { android: { usesCleartextTraffic: true } }],
    ['expo-camera', { cameraPermission: 'Scan the pairing QR code shown on your desktop to connect this phone.', microphonePermission: false, recordAudioAndroid: false }],
    ['expo-notifications', { icon: './assets/icon.png', color: '#0a0a0a', defaultChannel: PUSH_CHANNEL_ID }],
    'expo-secure-store',
    ['expo-splash-screen', { image: './assets/splash-icon.png', resizeMode: 'contain', backgroundColor: '#0a0a0a' }],
  ],
  extra: {
    ...(EAS_PROJECT_ID ? { eas: { projectId: EAS_PROJECT_ID } } : {}),
    pushChannelId: PUSH_CHANNEL_ID,
  },
});
