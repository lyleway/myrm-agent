import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { prepareSttSocketUrl } from '../sttSocketUrl';

const mintVoiceTicket = vi.hoisted(() => vi.fn<() => Promise<string | null>>());

vi.mock('@/lib/api', () => ({
  getWsUrl: (path: string) => `wss://desktop.test${path}`,
}));
vi.mock('@/lib/mobileRemote', () => ({
  mintVoiceTicket,
}));

const SOCKET = 'wss://desktop.test/ws/stt/stream';

beforeEach(() => {
  vi.resetAllMocks();
  vi.useFakeTimers();
  localStorage.clear();
  mintVoiceTicket.mockResolvedValue(null);
});

afterEach(() => {
  vi.useRealTimers();
});

describe('prepareSttSocketUrl', () => {
  it('starts the ticket trade at once, before anyone asks for the address', async () => {
    vi.useRealTimers();
    prepareSttSocketUrl();

    await vi.waitFor(() => expect(mintVoiceTicket).toHaveBeenCalledTimes(1));
  });

  it('puts the ticket, and only the ticket, in the address of a paired phone', async () => {
    mintVoiceTicket.mockResolvedValue('ticket-1');

    const url = await prepareSttSocketUrl()();

    expect(url).toBe(`${SOCKET}?ticket=ticket-1`);
    expect(url).not.toContain('pair');
  });

  it('is the bare socket when the page has no ticket to give', async () => {
    await expect(prepareSttSocketUrl()()).resolves.toBe(SOCKET);
  });

  it('keeps the sign-in token next to the ticket', async () => {
    localStorage.setItem('auth_token', 'login-1');
    mintVoiceTicket.mockResolvedValue('ticket-1');

    await expect(prepareSttSocketUrl()()).resolves.toBe(`${SOCKET}?token=login-1&ticket=ticket-1`);
  });

  it('uses the ticket it traded for while the microphone prompt was open', async () => {
    mintVoiceTicket.mockResolvedValue('ticket-1');
    const openUrl = prepareSttSocketUrl();

    vi.advanceTimersByTime(30_000);

    await expect(openUrl()).resolves.toBe(`${SOCKET}?ticket=ticket-1`);
    expect(mintVoiceTicket).toHaveBeenCalledTimes(1);
  });

  it('trades again when the prompt kept the first ticket waiting past its freshness', async () => {
    mintVoiceTicket.mockResolvedValueOnce('stale').mockResolvedValueOnce('fresh');
    const openUrl = prepareSttSocketUrl();

    vi.advanceTimersByTime(46_000);

    await expect(openUrl()).resolves.toBe(`${SOCKET}?ticket=fresh`);
    expect(mintVoiceTicket).toHaveBeenCalledTimes(2);
  });
});
