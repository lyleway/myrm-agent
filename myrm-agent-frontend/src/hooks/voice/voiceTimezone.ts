/**
 * [INPUT]
 * - @/store/useConfigStore::useConfigStore (POS: the time zone the user chose in settings; empty means automatic)
 * - @/lib/utils/messageUtils::getBrowserTimezone (POS: the browser's IANA zone)
 *
 * [OUTPUT]
 * - withSessionTimezone: a realtime-token request body plus the zone the user's clock is in.
 *
 * [POS]
 * A realtime voice session has no clock of its own: the server writes the user's local time into the session
 * instructions from this zone. It is the zone a chat message carries (setting first, browser second), so
 * "tomorrow at nine" means the same hour in voice and in chat.
 */

import { getBrowserTimezone } from '@/lib/utils/messageUtils';
import useConfigStore from '@/store/useConfigStore';

export const withSessionTimezone = <T extends object>(body: T): T & { timezone: string } => ({
  ...body,
  timezone: useConfigStore.getState().timezone || getBrowserTimezone(),
});
