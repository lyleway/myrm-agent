/**
 * [INPUT]
 * - Expo push project id, token and Android notification channel preferences from the native shell.
 *
 * [OUTPUT]
 * - MYRM_PUSH_CHANNEL_ID / buildPushChannelSpec: the shared Android notification channel settings.
 * - normalizeExpoProjectId / isExpoPushToken: validation of the EAS project and token values.
 *
 * [POS]
 * Pure push-channel contract shared by the mobile shell and its tests; network registration (APNs/FCM credentials,
 * device tokens) stays in the shell so this core never touches platform APIs.
 */

export const MYRM_PUSH_CHANNEL_ID = 'myrm-default';
export const MYRM_PUSH_CHANNEL_NAME = 'MyrmAgent';
export const MYRM_PUSH_LIGHT_COLOR = '#0a0a0a';

export interface PushChannelSpec {
  id: string;
  name: string;
  importance: 'max';
  vibrationPattern: readonly number[];
  lightColor: string;
  sound: string;
  showBadge: true;
  enableVibrate: true;
  enableLights: true;
  audioAttributes: {
    usage: 5;
    contentType: 4;
  };
}

export function buildPushChannelSpec(): PushChannelSpec {
  return {
    id: MYRM_PUSH_CHANNEL_ID,
    name: MYRM_PUSH_CHANNEL_NAME,
    importance: 'max',
    vibrationPattern: [0, 250, 250, 250],
    lightColor: MYRM_PUSH_LIGHT_COLOR,
    sound: 'default',
    showBadge: true,
    enableVibrate: true,
    enableLights: true,
    audioAttributes: { usage: 5, contentType: 4 },
  };
}

const PROJECT_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const EXPO_TOKEN = /^(?:Exponent|Expo)PushToken\[[A-Za-z0-9_-]{8,}\]$/;

export function normalizeExpoProjectId(raw: string | null | undefined): string | null {
  const trimmed = raw?.trim();
  if (!trimmed || !PROJECT_ID.test(trimmed)) {
    return null;
  }
  return trimmed.toLowerCase();
}

export function isExpoPushToken(raw: string | null | undefined): boolean {
  return typeof raw === 'string' && EXPO_TOKEN.test(raw);
}
