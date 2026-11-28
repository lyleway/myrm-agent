"""Read a git remote URL: which transport it needs, what a person may be shown, where a pull request is opened.

[INPUT]
- (none: pure functions)

[OUTPUT]
- RemoteLocation: transport, host and path of a remote
- parse_remote_url: ``None`` for any form this toolkit does not push to
- display_url: the URL without the credentials a URL may carry
- web_url / compare_url: the remote's page, and where to open a pull request by hand on the hosts that have one

[POS]
Pure parsing for the delivery step. A push may use ``https``, ``ssh`` (``ssh://`` and the ``user@host:path`` form) or a
local path (``file://`` or an absolute path); ``http://`` (the credential travels in clear text), ``git://``, ``ext::``
relative paths and hosts that start with ``-`` are refused, because the transport a URL needs decides which door the
network profile opens and a host must never be readable as an option.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

__all__ = ["RemoteLocation", "compare_url", "display_url", "parse_remote_url", "web_url"]

# ``[user@]host:path``: the colon comes before any slash and is not a Windows drive (``C:\\``).
_SCP_LIKE = re.compile(r"^(?:[^@/:\s]+@)?(?P<host>[^@/:\s]+):(?!//)(?P<path>[^\s].*)$")
_DRIVE_PATH = re.compile(r"^[A-Za-z]:[\\/]")
# ``<helper>::<address>``: git runs ``git-remote-<helper>`` (``ext::`` runs the command it is given).
_TRANSPORT_HELPER = re.compile(r"^[A-Za-z0-9_+.-]+::")
_GITLAB_HOST_HINT = "gitlab"


@dataclass(frozen=True, slots=True)
class RemoteLocation:
    transport: str  # "https", "ssh" or "file"
    host: str | None
    path: str  # ``owner/repo`` without ``.git`` for a hosted remote, the directory for a local one


def _hosted(transport: str, host: str, raw_path: str) -> RemoteLocation | None:
    # ssh reads a host that starts with ``-`` as one of its own options (``-oProxyCommand=...`` runs a command).
    if host.startswith("-"):
        return None
    return RemoteLocation(transport, host, raw_path.strip("/").removesuffix(".git"))


def parse_remote_url(url: str) -> RemoteLocation | None:
    """The location *url* names, or ``None`` when its transport is not one this toolkit pushes to."""
    url = url.strip()
    if not url or url.startswith("-") or _TRANSPORT_HELPER.match(url):
        return None
    if url.startswith("/") or _DRIVE_PATH.match(url):
        return RemoteLocation("file", None, url)
    if "://" in url:
        parts = urlsplit(url)
        if parts.scheme == "file" and not parts.netloc and parts.path:
            return RemoteLocation("file", None, parts.path)
        if parts.scheme in ("https", "ssh") and parts.hostname:
            return _hosted(parts.scheme, parts.hostname, parts.path)
        return None
    scp = _SCP_LIKE.match(url)
    if scp:
        return _hosted("ssh", scp.group("host"), scp.group("path"))
    return None


def display_url(url: str) -> str:
    """*url* with the user name and password of an ``https://user:token@host/...`` URL removed."""
    if "://" not in url:
        return url
    parts = urlsplit(url)
    if parts.username is None and parts.password is None:
        return url
    host = parts.hostname or ""
    netloc = f"{host}:{parts.port}" if parts.port else host
    return parts._replace(netloc=netloc).geturl()


def web_url(location: RemoteLocation) -> str | None:
    if location.host is None or not location.path:
        return None
    return f"https://{location.host}/{location.path}"


def compare_url(location: RemoteLocation, base: str, branch: str) -> str | None:
    """Where a pull request of *branch* into *base* is opened by hand: the host's own form on GitHub, GitLab and
    Bitbucket, the repository page on any other host."""
    page = web_url(location)
    if page is None:
        return None
    base_q, branch_q = quote(base, safe="/"), quote(branch, safe="/")
    host = location.host or ""
    if host == "github.com":
        return f"{page}/compare/{base_q}...{branch_q}?expand=1"
    if host == "bitbucket.org":
        return f"{page}/pull-requests/new?source={branch_q}&dest={base_q}"
    if _GITLAB_HOST_HINT in host:
        return (
            f"{page}/-/merge_requests/new"
            f"?merge_request%5Bsource_branch%5D={branch_q}&merge_request%5Btarget_branch%5D={base_q}"
        )
    return page
