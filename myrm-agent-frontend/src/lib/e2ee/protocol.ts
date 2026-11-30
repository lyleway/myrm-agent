/**
 * Wire constants of the remote-access E2EE protocol. The desktop side is `myrm-agent-server/app/remote_access/e2ee`;
 * both sides are held to the same bytes by `shared/config/e2ee_noise_vectors.json`.
 */
export const E2EE_PROTOCOL_VERSION = 2;

/** Handshake pattern and cipher suite; a protocol identifier, shown the same in every language. */
export const E2EE_ALGORITHM = 'Noise_NK_25519_ChaChaPoly_SHA256';

/** Mixed into the handshake hash: a transcript from another protocol or version cannot complete this one. */
export const E2EE_PROLOGUE = new TextEncoder().encode(`myrm-remote-e2ee/${E2EE_PROTOCOL_VERSION}`);

export const E2EE_HANDSHAKE_PATH = '/api/v1/remote-access/e2ee/handshake';
export const E2EE_SESSION_HEADER = 'X-E2EE-Session';
export const E2EE_PAIR_HEADER = 'X-E2EE-Pair-Token';
export const E2EE_CONTENT_TYPE = 'application/e2ee+json';

/** Error code of the plain 409 an unknown or expired session gets; the page answers it with a fresh handshake. */
export const E2EE_SESSION_UNKNOWN_CODE = 'e2ee_session_unknown';

/** Name of the SSE event that carries one sealed frame. */
export const E2EE_EVENT_NAME = 'e2ee_frame';

/** What the protocol needs of the network: `fetch` for a page, a scripted desktop for a test. */
export type Transport = (url: string, init?: RequestInit) => Promise<Response>;
