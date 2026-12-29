import Constants from 'expo-constants';
import * as Device from 'expo-device';
import * as Notifications from 'expo-notifications';
import { Platform } from 'react-native';
import {
  buildPushChannelSpec,
  isExpoPushToken,
  normalizeExpoProjectId,
} from '../../shared/client-core/push-channel';
import { loadStoredPushToken, saveStoredPushToken } from './storage';

export interface PushRegistrationResult {
  readonly ok: boolean;
  readonly token: string | null;
  readonly message: string;
}

export function configureNotificationHandler(): void {
  Notifications.setNotificationHandler({
    handleNotification: async () => ({
      shouldShowBanner: true,
      shouldShowList: true,
      shouldPlaySound: true,
      shouldSetBadge: true,
    }),
  });
}

/** Creates the Android channel this app's push messages use; iOS has no channel concept. */
export async function configurePushChannelAsync(): Promise<void> {
  configureNotificationHandler();
  if (Platform.OS !== 'android') {
    return;
  }
  const spec = buildPushChannelSpec();
  await Notifications.setNotificationChannelAsync(spec.id, {
    name: spec.name,
    importance: Notifications.AndroidImportance.MAX,
    vibrationPattern: [...spec.vibrationPattern],
    lightColor: spec.lightColor,
    sound: spec.sound,
    showBadge: spec.showBadge,
    enableVibrate: spec.enableVibrate,
    enableLights: spec.enableLights,
    audioAttributes: {
      usage: Notifications.AndroidAudioUsage.NOTIFICATION,
      contentType: Notifications.AndroidAudioContentType.SONIFICATION,
    },
  });
}

function configuredProjectId(): string | null {
  const extra = Constants.expoConfig?.extra as { eas?: { projectId?: unknown } } | undefined;
  const embedded = typeof extra?.eas?.projectId === 'string' ? extra.eas.projectId : undefined;
  const easToken = Constants.easConfig?.projectId;
  return normalizeExpoProjectId(embedded ?? easToken ?? process.env.EXPO_PUBLIC_EAS_PROJECT_ID ?? null);
}

export async function registerPushTokenAsync(): Promise<PushRegistrationResult> {
  await configurePushChannelAsync();
  const existing = await loadStoredPushToken();
  if (existing && isExpoPushToken(existing)) {
    return { ok: true, token: existing, message: 'Push token is already registered on this device.' };
  }
  if (!Device.isDevice) {
    return { ok: false, token: null, message: 'Push notifications require a physical device.' };
  }
  const projectId = configuredProjectId();
  if (!projectId) {
    return { ok: false, token: null, message: 'Set EAS_PROJECT_ID when prebuilding to enable Expo push tokens.' };
  }
  const permission = await Notifications.requestPermissionsAsync();
  if (!permission.granted) {
    return { ok: false, token: null, message: 'Notification permission was not granted.' };
  }
  const result = await Notifications.getExpoPushTokenAsync({ projectId });
  if (!isExpoPushToken(result.data)) {
    return { ok: false, token: null, message: 'The push service returned an unexpected token.' };
  }
  await saveStoredPushToken(result.data);
  return { ok: true, token: result.data, message: 'Push channel is ready on this device.' };
}
