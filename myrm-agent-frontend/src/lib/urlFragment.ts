/**
 * The `#key=value&...` part of the address. A fragment is never sent to a server, a tunnel or a relay, so it is where
 * a link can hand the page a secret (the pairing token) and the desktop's key without anyone on the path seeing them.
 */
function fragmentOf(url: string): URLSearchParams {
  const start = url.indexOf('#');
  return new URLSearchParams(start === -1 ? '' : url.slice(start + 1));
}

/** The value of one fragment parameter of a link, `undefined` when it is absent or empty. */
export function fragmentParamOf(url: string, name: string): string | undefined {
  return fragmentOf(url).get(name) || undefined;
}

/** The value of one fragment parameter of this page's address. */
export function readFragmentParam(name: string): string | undefined {
  return typeof window === 'undefined' ? undefined : fragmentParamOf(window.location.href, name);
}

/** Removes one fragment parameter from this page's address in place (no history entry), keeping the others. */
export function removeFragmentParam(name: string): void {
  if (typeof window === 'undefined') {
    return;
  }
  const params = fragmentOf(window.location.href);
  if (!params.has(name)) {
    return;
  }
  params.delete(name);
  const rest = params.toString();
  window.history.replaceState(
    null,
    '',
    `${window.location.pathname}${window.location.search}${rest ? `#${rest}` : ''}`,
  );
}
