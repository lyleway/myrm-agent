"""FetchTargetGuard policy matrix: which URLs a web_fetch request may contact.

Cloud policy (no private networks): every address must be public. Local policy: the origin the fetch
was aimed at may be private; any other private origin, legacy-spelled loopback and hostnames that
resolve to loopback, link-local or metadata included, and cloud metadata never may. The local
policy's name lookup is answered from a table so the tests never touch the network.
"""

from __future__ import annotations

import ipaddress

import pytest

from myrm_agent_harness.core.security.guards.ssrf import SSRFSecurityError
from myrm_agent_harness.core.security.guards.url_allowlist import URLAllowlistGuard
from myrm_agent_harness.toolkits.web_fetch.fetchers.target_guard import FetchTargetGuard

_PUBLIC_ADDRESS = "93.184.216.34"
_DNS_ANSWERS: dict[str, str | None] = {
    "rebind.example": "127.0.0.1",
    "xn--rbind-bsa.example": "127.0.0.1",
    "linklocal.example": "169.254.10.10",
    "creds.example": "169.254.169.254",
    "wireserver.example": "168.63.129.16",
    "aliyun.example": "100.100.100.200",
    "awsv6.example": "fd00:ec2::254",
    "proxied.example": "198.18.0.7",
    "dead.example": None,
}


@pytest.fixture(autouse=True)
def _name_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    async def answer(hostname: str) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, ...]:
        address = _DNS_ANSWERS.get(hostname, _PUBLIC_ADDRESS)
        return () if address is None else (ipaddress.ip_address(address),)

    monkeypatch.setattr("myrm_agent_harness.core.security.redirect_hop_guard.hop_evaluator.resolve_addresses", answer)


def _local(requested: str, allowed_hosts: list[str] | None = None) -> FetchTargetGuard:
    return FetchTargetGuard(
        requested_url=requested,
        allow_private_networks=True,
        allowed_hosts=allowed_hosts or [],
        ssrf_shield=True,
        network_blocklist=(),
    )


def _cloud(requested: str = "https://example.com/", allowed_hosts: list[str] | None = None) -> FetchTargetGuard:
    return FetchTargetGuard(
        requested_url=requested,
        allow_private_networks=False,
        allowed_hosts=allowed_hosts or [],
        ssrf_shield=True,
        network_blocklist=(),
    )


@pytest.mark.asyncio
class TestLocalPolicy:
    @pytest.mark.parametrize(
        "requested",
        [
            "http://localhost:3000/app",
            "http://127.0.0.1:8080/",
            "http://192.168.1.20/dashboard",
            "http://[::1]:9000/",
            "http://devbox.local:5173/",
        ],
    )
    async def test_requested_private_origin_is_reachable(self, requested: str) -> None:
        guard = _local(requested)

        assert await guard.pin(requested) == ()

    async def test_same_origin_redirect_is_reachable(self) -> None:
        guard = _local("http://localhost:3000/start")

        await guard.pin("http://localhost:3000/final")

    @pytest.mark.parametrize(
        "hop",
        [
            "http://localhost:4000/",  # other port = other origin
            "https://localhost:3000/",  # other scheme = other origin
            "http://127.0.0.1:3000/",  # other host spelling = other origin
            "http://10.0.0.5/",
            "http://192.168.0.1/admin",
            "http://[::1]:3000/",
            "http://[::]:3000/",  # the unspecified address dials the local host
            "http://[::ffff:10.0.0.5]/",
            "http://printer.local/",
            "http://127%2e0%2e0%2e1:3000/",  # a client decodes the host and dials 127.0.0.1
            "http://local%68ost:3000/",
        ],
    )
    async def test_other_private_origins_are_blocked(self, hop: str) -> None:
        guard = _local("http://localhost:3000/start")

        with pytest.raises(SSRFSecurityError):
            await guard.pin(hop)

    @pytest.mark.parametrize(
        "spelling",
        ["http://2130706433:7000/", "http://0x7f.0.0.1:7000/", "http://0177.0.0.1:7000/", "http://127.1:7000/"],
    )
    async def test_legacy_loopback_spellings_are_judged_as_the_address_they_dial(self, spelling: str) -> None:
        guard = _local("http://localhost:3000/start")

        with pytest.raises(SSRFSecurityError):
            await guard.pin(spelling)

    async def test_requested_legacy_spelling_grants_its_canonical_origin(self) -> None:
        guard = _local("http://2130706433:7000/page")

        await guard.pin("http://127.0.0.1:7000/other")

    @pytest.mark.parametrize("granted", ["http://rébind.example:3000/start", "http://xn--rbind-bsa.example:3000/start"])
    @pytest.mark.parametrize(
        "same_origin",
        ["http://rébind.example:3000/final", "http://RÉBIND.example.:3000/final", "http://xn--rbind-bsa.example:3000/"],
    )
    async def test_every_spelling_of_the_requested_origin_is_that_origin(self, granted: str, same_origin: str) -> None:
        await _local(granted).pin(same_origin)

    @pytest.mark.parametrize("other_port", ["http://rébind.example:4000/", "http://xn--rbind-bsa.example:4000/"])
    async def test_a_unicode_host_is_resolved_under_the_name_a_client_dials(self, other_port: str) -> None:
        """The table answers only for the Punycode name; a lookup under the Unicode text would find a public host."""
        guard = _local("http://rébind.example:3000/start")

        with pytest.raises(SSRFSecurityError, match="resolves to"):
            await guard.pin(other_port)

    @pytest.mark.parametrize(
        "requested", ["http://localhost:3000\\@evil.test/", "http://localhost:99999/", "http://local%68ost:3000/"]
    )
    async def test_a_requested_url_with_no_canonical_form_is_never_reachable(self, requested: str) -> None:
        guard = _local(requested)

        with pytest.raises(SSRFSecurityError):
            await guard.pin(requested)

    @pytest.mark.parametrize(
        "metadata",
        [
            "http://169.254.169.254/latest/meta-data/",
            "http://[::ffff:169.254.169.254]/",
            "http://metadata.google.internal/computeMetadata/v1/",
            "http://2852039166/",  # 169.254.169.254 as a decimal integer
            "http://169.254.169.%32%35%34/latest/meta-data/",  # 169.254.169.254 with percent-encoded octets
            "http://168.63.129.16/machine/",  # a public address: only the named list stops it
            "http://[::ffff:168.63.129.16]/machine/",  # the same address written as an IPv4-mapped IPv6 literal
            "http://100.100.100.200/latest/meta-data/",  # inside the CGNAT range the name lookup leaves unjudged
            "http://[::ffff:100.100.100.200]/latest/meta-data/",
            "http://[fd00:ec2::254]/latest/meta-data/",  # inside the ULA range a private origin can be granted
            "http://instance-data/latest/api/token",
            "http://metadata.tencentyun.com/latest/meta-data/",
        ],
    )
    async def test_cloud_metadata_is_never_reachable_not_even_when_requested(self, metadata: str) -> None:
        guard = _local(metadata)

        with pytest.raises(SSRFSecurityError):
            await guard.pin(metadata)

    @pytest.mark.parametrize(
        "hop",
        [
            "http://rebind.example/",  # resolves to 127.0.0.1
            "http://linklocal.example:8080/",
            "http://creds.example/latest/meta-data/",  # resolves to 169.254.169.254
            "http://wireserver.example/machine/",  # resolves to 168.63.129.16
            "http://aliyun.example/latest/meta-data/",  # resolves to 100.100.100.200
            "http://awsv6.example/latest/meta-data/",  # resolves to fd00:ec2::254
        ],
    )
    async def test_hostnames_resolving_to_a_local_address_are_blocked_as_redirect_hops(self, hop: str) -> None:
        guard = _local("http://localhost:3000/start")

        with pytest.raises(SSRFSecurityError, match="resolves to"):
            await guard.pin(hop)

    async def test_a_requested_hostname_resolving_to_loopback_is_reachable_at_that_address_only(self) -> None:
        guard = _local("http://rebind.example:3000/start")

        assert await guard.pin("http://rebind.example:3000/final") == ("127.0.0.1",)

    @pytest.mark.parametrize("host", ["creds.example", "wireserver.example", "aliyun.example", "awsv6.example"])
    async def test_cloud_metadata_behind_a_hostname_is_never_reachable_not_even_when_requested(self, host: str) -> None:
        guard = _local(f"http://{host}/")

        with pytest.raises(SSRFSecurityError, match="metadata"):
            await guard.pin(f"http://{host}/")

    @pytest.mark.parametrize(
        ("hop", "pinned"),
        [
            (
                "http://proxied.example/",
                ("198.18.0.7",),
            ),  # an address the policy does not judge is still the dialed one
            ("http://dead.example/", ()),  # nothing answered, so nothing was judged and the client resolves the name
        ],
    )
    async def test_what_a_proxy_hands_out_or_a_dns_that_cannot_answer_does_not_block(
        self, hop: str, pinned: tuple[str, ...]
    ) -> None:
        guard = _local("http://localhost:3000/start")

        assert await guard.pin(hop) == pinned

    @pytest.mark.parametrize(
        ("public", "pinned"),
        [
            ("http://8.8.8.8/", ()),  # a literal address dials itself
            ("https://example.com/path", (_PUBLIC_ADDRESS,)),
            ("https://sub.example.org:8443/", (_PUBLIC_ADDRESS,)),
        ],
    )
    async def test_public_targets_are_reachable_at_the_addresses_that_were_judged(
        self, public: str, pinned: tuple[str, ...]
    ) -> None:
        guard = _local("http://localhost:3000/start")

        assert await guard.pin(public) == pinned

    @pytest.mark.parametrize(
        "url",
        ["file:///etc/passwd", "ftp://example.com/", "http://example.com\t@169.254.169.254/", "http://", "http://\\x"],
    )
    async def test_unusable_urls_are_blocked(self, url: str) -> None:
        guard = _local("http://localhost:3000/start")

        with pytest.raises(SSRFSecurityError):
            await guard.pin(url)

    async def test_allowed_internal_host_is_reachable_as_a_redirect_hop(self) -> None:
        guard = _local("http://localhost:3000/start", allowed_hosts=["10.0.0.5"])

        await guard.pin("http://10.0.0.5/api")

    async def test_skill_domain_allowlist_still_applies_to_the_requested_origin(self) -> None:
        guard = _local("http://localhost:3000/start")

        with URLAllowlistGuard.apply(["example.com"]), pytest.raises(SSRFSecurityError):
            await guard.pin("http://localhost:3000/start")

    async def test_the_skill_domain_allowlist_is_read_in_the_spelling_a_client_dials(self) -> None:
        guard = _local("http://localhost:3000/start")

        with URLAllowlistGuard.apply(["straße.de"]):
            await guard.pin("https://STRAßE.de./x")
            with pytest.raises(SSRFSecurityError):
                await guard.pin("https://strasse.de/x")


@pytest.mark.asyncio
class TestCloudPolicy:
    @pytest.mark.parametrize(
        "hop",
        [
            "http://127.0.0.1/",
            "http://localhost/",
            "http://[::1]/",
            "http://10.0.0.5/",
            "http://169.254.169.254/",
            "http://168.63.129.16/machine/",  # a public address: only the named list stops it
            "http://100.100.100.200/latest/meta-data/",
            "http://[fd00:ec2::254]/latest/meta-data/",
        ],
    )
    async def test_private_targets_are_blocked(self, hop: str) -> None:
        with pytest.raises(SSRFSecurityError):
            await _cloud().pin(hop)

    async def test_requesting_a_private_origin_does_not_grant_it(self) -> None:
        guard = _cloud(requested="http://127.0.0.1:3000/")

        with pytest.raises(SSRFSecurityError):
            await guard.pin("http://127.0.0.1:3000/")

    async def test_allowed_internal_host_is_reachable(self) -> None:
        guard = _cloud(allowed_hosts=["127.0.0.1"])

        assert await guard.pin("http://127.0.0.1:3000/") == ()

    async def test_public_literal_is_its_own_address(self) -> None:
        assert await _cloud().pin("http://8.8.8.8/") == ("8.8.8.8",)


class TestCanonicalUrl:
    """The spelling a hop is judged and dialed in, whichever policy is in force."""

    @pytest.mark.parametrize(
        ("written", "canonical"),
        [
            ("HTTP://EXAMPLE.com./a%2Fb?x=1&y=%7E#frag", "http://example.com/a%2Fb?x=1&y=%7E#frag"),
            ("http://0x7f.1:8080/", "http://127.0.0.1:8080/"),
            ("http://straße.test/", "http://xn--strae-oqa.test/"),
            ("http://a\u200db.test/", "http://xn--ab-m1t.test/"),
            ("https://user:pw@[0:0:0:0:0:0:0:1]:9000/p", "https://user:pw@[::1]:9000/p"),
        ],
    )
    @pytest.mark.parametrize("guard", [_cloud(), _local("http://localhost:3000/")], ids=["cloud", "local"])
    def test_only_the_scheme_and_the_host_are_rewritten(
        self, guard: FetchTargetGuard, written: str, canonical: str
    ) -> None:
        assert guard.canonical_url(written) == canonical

    @pytest.mark.parametrize(
        "url", ["http://localhost:3000\\@evil.test/", "http://local%68ost:3000/", "http://localhost:99999/"]
    )
    @pytest.mark.parametrize("guard", [_cloud(), _local("http://localhost:3000/")], ids=["cloud", "local"])
    def test_a_url_with_no_canonical_spelling_is_refused(self, guard: FetchTargetGuard, url: str) -> None:
        with pytest.raises(SSRFSecurityError):
            guard.canonical_url(url)
