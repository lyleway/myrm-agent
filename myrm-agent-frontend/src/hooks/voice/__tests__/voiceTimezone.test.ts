import { afterEach, describe, expect, it } from 'vitest';
import { withSessionTimezone } from '@/hooks/voice/voiceTimezone';
import { getBrowserTimezone } from '@/lib/utils/messageUtils';
import useConfigStore from '@/store/useConfigStore';

describe('withSessionTimezone', () => {
  afterEach(() => {
    useConfigStore.setState({ timezone: '' });
  });

  it('adds the zone the user chose in settings and keeps the rest of the body', () => {
    useConfigStore.setState({ timezone: 'Asia/Tokyo' });

    expect(withSessionTimezone({ agent_id: 'a', model: 'm' })).toEqual({
      agent_id: 'a',
      model: 'm',
      timezone: 'Asia/Tokyo',
    });
  });

  it("falls back to the browser's zone while the setting is automatic", () => {
    useConfigStore.setState({ timezone: '' });

    expect(withSessionTimezone({ agent_id: 'a' }).timezone).toBe(getBrowserTimezone());
  });
});
