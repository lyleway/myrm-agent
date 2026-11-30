/** @vitest-environment jsdom */
import { render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ImaSyncPanel from '../ImaSyncPanel';
import { UP_TO_DATE } from './imaFixtures';

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));

function renderPanel(nextRunAt: string) {
  return render(
    <ImaSyncPanel
      status={{ ...UP_TO_DATE, job: { state: 'active', next_run_at: nextRunAt } }}
      busy={null}
      onSyncNow={vi.fn()}
      onPause={vi.fn()}
      onResume={vi.fn()}
      onCompile={vi.fn()}
      onOpenReport={vi.fn()}
    />,
  );
}

describe('ImaSyncPanel next automatic check', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  // The check is a cron job, whose next run is stored as UTC and sent without an offset (`2031-01-15T02:30:00`),
  // which `new Date` reads as the viewer's own clock: the time would be off by the viewer's offset.
  it.each(['Asia/Shanghai', 'America/New_York'])('shows the next check on the clock of the viewer in %s', (zone) => {
    vi.stubEnv('TZ', zone);

    const { container } = renderPanel('2031-01-15T02:30:00');

    expect(container.textContent).toContain(new Date('2031-01-15T02:30:00Z').toLocaleString('en'));
    expect(container.textContent).not.toContain(new Date('2031-01-15T02:30:00').toLocaleString('en'));
  });
});
