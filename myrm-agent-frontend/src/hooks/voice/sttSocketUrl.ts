/**
 * [INPUT]
 * - @/lib/api::getWsUrl (POS: WS URL builder)
 * - @/lib/mobileRemote::mintVoiceTicket (POS: trades a paired phone's pair token for a one-minute voice ticket, in the E2EE seal)
 *
 * [OUTPUT]
 * - prepareSttSocketUrl: starts the ticket trade at once; returns a function that resolves the socket address
 *
 * [POS]
 * Builds the streaming STT socket address. A WebSocket address is what a tunnel reads, so it carries a one-minute
 * voice ticket (and the sign-in token, when there is one) and never the pair token; the ticket is traded for while the
 * microphone prompt is open, and again when the prompt kept it waiting for most of that minute.
 */

import { getWsUrl } from '@/lib/api';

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
function tradeVoiceTicket(): Promise<string | null> {
  return import('@/lib/mobileRemote')
    .then(({ mintVoiceTicket }) => mintVoiceTicket())
    .catch(() => null);
}

export function prepareSttSocketUrl(): () => Promise<string> {
  const startedAt = Date.now();
  const traded = tradeVoiceTicket();
  return async () => {
    const ticket = Date.now() - startedAt > TICKET_MAX_AGE_MS ? await tradeVoiceTicket() : await traded;
    return sttSocketUrl(ticket);
  };
}
