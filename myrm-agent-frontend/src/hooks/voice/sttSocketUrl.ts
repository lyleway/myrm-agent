import { getWsUrl } from '@/lib/api';
import { mintVoiceTicket } from '@/lib/mobileRemote';

/** The desktop honours a ticket for a minute; one that has waited longer than this is traded for again, not risked. */
const TICKET_MAX_AGE_MS = 45_000;

function sttSocketUrl(ticket: string | null): string {
  const params = new URLSearchParams();
  const token = typeof window !== 'undefined' ? localStorage.getItem('auth_token') : null;
  if (token) {
    params.set('token', token);
  }
  if (ticket) {
    params.set('ticket', ticket);
  }
  const query = params.toString();
  const base = getWsUrl('/ws/stt/stream');
  return query ? `${base}?${query}` : base;
}

/**
 * Starts the ticket trade at once, so it runs while the microphone prompt is open, and returns what finishes the
 * job: the streaming STT socket address, with a fresh ticket when the prompt kept the first one waiting too long.
 * The address carries no pair token, only the ticket (see `mintVoiceTicket`).
 */
export function prepareSttSocketUrl(): () => Promise<string> {
  const startedAt = Date.now();
  const traded = mintVoiceTicket();
  return async () => sttSocketUrl(Date.now() - startedAt > TICKET_MAX_AGE_MS ? await mintVoiceTicket() : await traded);
}
