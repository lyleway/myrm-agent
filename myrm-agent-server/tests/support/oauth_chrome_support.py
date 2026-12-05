"""@input: tests.support.chrome_mcp_e2e (the E2E backend HTTP client)
@output: MCP_OAUTH, GOOGLE_OAUTH, RESULT_PAGE_JS, data_of, scripts_of, assert_policy_held, status_of, mcp_connected
@pos: [T] What the OAuth Chrome E2Es read: the result page in the browser (RESULT_PAGE_JS, scripts_of and assert_policy_held, which checks the browser enforces the page's policy) and the outcome of an attempt through the API (status_of, mcp_connected), with the route prefixes of the two integrations. Shared by the callback and the authorization-flow E2E modules.
"""

from __future__ import annotations

from tests.support.chrome_mcp_e2e import http_json

MCP_OAUTH = "/api/v1/integrations/mcp/oauth"
GOOGLE_OAUTH = "/api/v1/integrations/google-workspace/oauth"

RESULT_PAGE_JS = """(() => {
  const heading = document.querySelector('main.card h1');
  const navigation = performance.getEntriesByType('navigation')[0];
  const detail = document.querySelector('.detail');
  const shown = {
    ready: Boolean(heading) && Boolean(navigation),
    url: location.href,
    status: navigation ? navigation.responseStatus : null,
    fetched: navigation ? navigation.transferSize > 0 : false,
    heading: heading ? Array.from(heading.querySelectorAll('span'), (span) => span.textContent) : [],
    tone: document.querySelector('svg.icon')?.getAttribute('class') ?? null,
    detail: detail ? detail.textContent : null,
    detailElements: detail ? detail.querySelectorAll('*').length : 0,
    scripts: Array.from(document.scripts, (script) => script.textContent),
    handlerRan: window.__oauthProbe ?? null,
    styled: getComputedStyle(document.body).display === 'flex',
  };
  if (shown.ready) {
    // A script the page did not ship: the browser enforces the page's policy only if this one never runs.
    const injected = document.createElement('script');
    injected.textContent = 'window.__policyProbe = 1';
    document.body.appendChild(injected);
    shown.injectedScriptRan = window.__policyProbe ?? null;
  }
  return shown;
})()"""


def data_of(envelope: object) -> dict[str, object]:
    """The ``data`` object of an API answer."""
    assert isinstance(envelope, dict), envelope
    data = envelope.get("data")
    assert isinstance(data, dict), envelope
    return data


def scripts_of(shown: dict[str, object]) -> list[str]:
    """The scripts a page read with ``RESULT_PAGE_JS`` carries."""
    scripts = shown["scripts"]
    assert isinstance(scripts, list), shown
    return [str(script) for script in scripts]


def assert_policy_held(shown: dict[str, object]) -> None:
    """The browser refused the script ``RESULT_PAGE_JS`` slipped into the page, so the page's policy is in force."""
    assert shown["injectedScriptRan"] is None, f"a script the page did not ship ran in it: {shown}"


def status_of(api_url: str, state: str, *, oauth: str = MCP_OAUTH) -> object:
    """The status the backend reports for the attempt ``state`` of the integration under ``oauth``."""
    return data_of(http_json("GET", f"{api_url}{oauth}/status/{state}"))["status"]


def mcp_connected(api_url: str, server_name: str) -> bool:
    return server_name in data_of(http_json("GET", f"{api_url}{MCP_OAUTH}/status"))
