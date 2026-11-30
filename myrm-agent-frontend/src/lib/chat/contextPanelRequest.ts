/**
 * [INPUT]
 * - Browser CustomEvent API
 *
 * [OUTPUT]
 * - requestContextPanel: asks the context panel on screen to open; true when one took the request
 * - onContextPanelRequest: registers the panel that answers the request; returns its unregister function
 *
 * [POS]
 * Contract between the `/context` command and the context usage ring. The event is cancelable and the panel that
 * opens cancels it, so the command can tell "opened" from "no panel on screen to open".
 */

const OPEN_CONTEXT_PANEL_EVENT = 'myrm:open-context-panel';

export function requestContextPanel(): boolean {
  if (typeof window === 'undefined') {
    return false;
  }
  // `dispatchEvent` returns false when a listener canceled the event, which is how a panel says it took the request.
  return !window.dispatchEvent(new CustomEvent(OPEN_CONTEXT_PANEL_EVENT, { cancelable: true }));
}

export function onContextPanelRequest(open: () => void): () => void {
  const handleRequest = (event: Event) => {
    event.preventDefault();
    open();
  };
  window.addEventListener(OPEN_CONTEXT_PANEL_EVENT, handleRequest);
  return () => window.removeEventListener(OPEN_CONTEXT_PANEL_EVENT, handleRequest);
}
