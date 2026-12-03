/**
 * [INPUT]
 * ./messageRequest (POS: Facade of the chat message request layer)
 *
 * [OUTPUT]
 * loadMessageRequest: loads the request layer on the first call and returns its module
 *
 * [POS]
 * The lazy import site the chat store sends and recovers through: the request pipeline reads the stores, so a static
 * import from the store would form an import cycle. Every caller shares this one expression, so a single call fetches
 * the lazy chunks for all of them. A cold dev page waits about 15 s for a lazy chunk the first time it asks; the E2E
 * bridge calls this when it mounts and again before a send, so that wait is over before the send starts.
 */

export const loadMessageRequest = () => import('./messageRequest');
