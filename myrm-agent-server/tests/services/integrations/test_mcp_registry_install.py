"""Unit tests for turning registry ``server.json`` files into install options."""

from __future__ import annotations

import pytest

from app.core.types import MCPServerConfig
from app.schemas.mcp_registry import RegistryInstallOption
from app.services.integrations.mcp_posture import run_mcp_config_scan
from app.services.integrations.mcp_registry_install import InstallPolicy, build_install_options, is_retired_listing
from app.services.integrations.mcp_registry_upstream import UpstreamServer

STRICT = InstallPolicy(allow_stdio=True, require_https=True)
URL = "https://mcp.acme.dev/mcp"


def _server(**parts: object) -> UpstreamServer:
    """A ``server.json`` as the registry serves it (camelCase wire format)."""
    return UpstreamServer.model_validate({"name": "io.acme/tool", "description": "Acme tool", "version": "1.0.0", **parts})


def _remote(**fields: object) -> dict[str, object]:
    return {"type": "streamable-http", "url": URL, **fields}


def _package(**fields: object) -> dict[str, object]:
    return {"registryType": "npm", "identifier": "@acme/mcp", "version": "1.2.3", "transport": {"type": "stdio"}, **fields}


def _options(policy: InstallPolicy = STRICT, **parts: object) -> list[RegistryInstallOption]:
    return build_install_options(_server(**parts), policy)


def _only(**parts: object) -> RegistryInstallOption:
    [option] = _options(**parts)
    return option


class TestRemoteOptions:
    def test_streamable_http_remote_without_inputs(self) -> None:
        option = _only(remotes=[_remote()])

        assert (option.transport, option.url, option.headers, option.inputs) == ("streamable_http", URL, {}, [])
        assert option.command is None
        assert option.args == []

    def test_sse_remote_keeps_its_transport(self) -> None:
        assert _only(remotes=[_remote(type="sse")]).transport == "sse"

    def test_header_slots_are_split_into_fixed_values_secrets_and_inputs(self) -> None:
        option = _only(
            remotes=[
                _remote(
                    headers=[
                        {"name": "X-Api-Version", "value": "2024-01-01"},
                        {"name": "Authorization", "description": "Bearer token", "isRequired": True, "isSecret": True},
                        {"name": "X-Api-Key"},
                        {"name": "X-Region", "description": "Region", "default": "eu", "choices": ["eu", "us"]},
                    ]
                )
            ]
        )

        assert option.headers == {"X-Api-Version": "2024-01-01"}
        slots = {slot.name: slot for slot in option.inputs}
        assert list(slots) == ["Authorization", "X-Api-Key", "X-Region"]
        assert (slots["Authorization"].target, slots["Authorization"].secret, slots["Authorization"].required) == (
            "header",
            True,
            True,
        )
        # A credential-looking name is a secret even when the publisher did not flag it.
        assert slots["X-Api-Key"].secret is True
        assert (slots["X-Region"].secret, slots["X-Region"].default, slots["X-Region"].choices) == (False, "eu", ["eu", "us"])

    def test_a_secret_never_carries_a_value_a_default_or_choices(self) -> None:
        option = _only(
            remotes=[
                _remote(
                    headers=[
                        {"name": "Authorization", "value": "Bearer abcdef0123456789"},
                        {"name": "X-Token", "isSecret": True, "default": "abc", "choices": ["abc"]},
                    ]
                )
            ]
        )

        assert option.headers == {}
        assert [(slot.name, slot.secret, slot.default, slot.choices) for slot in option.inputs] == [
            ("Authorization", True, None, []),
            ("X-Token", True, None, []),
        ]

    def test_a_repeated_header_name_keeps_the_first_slot(self) -> None:
        option = _only(remotes=[_remote(headers=[{"name": "X-Region", "default": "eu"}, {"name": "X-Region", "default": "us"}])])

        assert [(slot.name, slot.default) for slot in option.inputs] == [("X-Region", "eu")]

    @pytest.mark.parametrize(
        "remote",
        [
            pytest.param(_remote(url="https://{tenant}.acme.dev/mcp", variables={"tenant": {}}), id="templated-url"),
            pytest.param(_remote(url="https://{tenant}.acme.dev/mcp"), id="braces-without-variables"),
            pytest.param(_remote(url="http://mcp.acme.dev/mcp"), id="plain-http-under-strict-policy"),
            pytest.param(_remote(url="ftp://mcp.acme.dev/mcp"), id="not-http"),
            pytest.param(_remote(url="https://user:pass@mcp.acme.dev/mcp"), id="credentials-in-url"),
            pytest.param(_remote(url="https:///mcp"), id="no-host"),
            pytest.param(_remote(url="https://mcp.acme.dev/mcp\0"), id="nul-in-url"),
            pytest.param({"type": "streamable-http"}, id="no-url"),
            pytest.param(_remote(type="websocket"), id="unknown-transport"),
            pytest.param(
                _remote(headers=[{"name": "Authorization", "value": "Bearer {token}", "variables": {"token": {}}}]),
                id="templated-header",
            ),
            pytest.param(_remote(headers=[{"name": "Bad Header"}]), id="invalid-header-name"),
            pytest.param(_remote(headers=[{"name": "X-Mode", "value": "a{b"}]), id="braces-in-header-value"),
        ],
    )
    def test_a_remote_with_anything_unfillable_gets_no_option(self, remote: dict[str, object]) -> None:
        assert _options(remotes=[remote]) == []

    def test_plain_http_is_offered_when_https_is_not_required(self) -> None:
        options = _options(InstallPolicy(allow_stdio=True, require_https=False), remotes=[_remote(url="http://mcp.acme.dev/mcp")])

        assert [option.url for option in options] == ["http://mcp.acme.dev/mcp"]


class TestRetiredHost:
    """Smithery's hosting has shut down: an endpoint there never connects, so it is neither offered nor worth listing."""

    RETIRED_URLS = (
        "https://server.smithery.ai/@acme/git/mcp",
        "https://SERVER.Smithery.AI/@acme/git/mcp",
        "https://smithery.ai/mcp",
        "https://{tenant}.smithery.ai/mcp",
    )

    @pytest.mark.parametrize("url", RETIRED_URLS)
    def test_an_endpoint_on_it_is_no_option_and_the_entry_is_not_worth_listing(self, url: str) -> None:
        server = _server(remotes=[_remote(url=url)])

        assert build_install_options(server, STRICT) == []
        assert is_retired_listing(server) is True

    @pytest.mark.parametrize(
        "url", ["https://notsmithery.ai/mcp", "https://smithery.ai.example.com/mcp", "https://mcp.acme.dev/smithery.ai"]
    )
    def test_a_lookalike_host_is_not_it(self, url: str) -> None:
        server = _server(remotes=[_remote(url=url)])

        assert [option.url for option in build_install_options(server, STRICT)] == [url]
        assert is_retired_listing(server) is False

    def test_another_way_in_keeps_the_entry_listed_and_installable(self) -> None:
        dead = _remote(url="https://server.smithery.ai/@acme/git/mcp")
        by_remote = _server(remotes=[dead, _remote()])
        by_package = _server(remotes=[dead], packages=[_package()])

        assert is_retired_listing(by_remote) is False
        assert is_retired_listing(by_package) is False
        assert [option.url for option in build_install_options(by_remote, STRICT)] == [URL]
        assert [option.transport for option in build_install_options(by_package, STRICT)] == ["stdio"]

    @pytest.mark.parametrize(
        "parts", [{}, {"remotes": [{"type": "streamable-http"}]}, {"remotes": [_remote(url="https://[::1")]}]
    )
    def test_an_entry_with_no_readable_endpoint_is_not_called_retired(self, parts: dict[str, object]) -> None:
        assert is_retired_listing(_server(**parts)) is False


class TestPackageOptions:
    def test_npm_package_is_launched_pinned_with_npx(self) -> None:
        option = _only(packages=[_package()])

        assert (option.transport, option.command, option.args) == ("stdio", "npx", ["-y", "@acme/mcp@1.2.3"])
        assert option.url is None

    def test_pypi_package_is_launched_pinned_with_uvx(self) -> None:
        option = _only(packages=[_package(registryType="pypi", identifier="mcp-acme", version="2024.1.0")])

        assert (option.command, option.args) == ("uvx", ["mcp-acme==2024.1.0"])

    def test_package_arguments_are_taken_literally_and_in_order(self) -> None:
        option = _only(
            packages=[
                _package(
                    packageArguments=[
                        {"type": "positional", "value": "stdio"},
                        {"type": "named", "name": "--port", "value": "8080"},
                        {"type": "positional", "description": "optional and open"},
                        {"type": "named", "name": "--mode", "isRequired": True, "default": "fast"},
                        {"type": "named", "name": "--verbose", "default": "x"},
                    ]
                )
            ]
        )

        assert option.args == ["-y", "@acme/mcp@1.2.3", "stdio", "--port", "8080", "--mode", "fast"]

    def test_the_publishers_own_npx_yes_flag_is_not_repeated(self) -> None:
        option = _only(packages=[_package(runtimeHint="npx", runtimeArguments=[{"type": "positional", "value": "-y"}])])

        assert option.args == ["-y", "@acme/mcp@1.2.3"]

    def test_the_public_registry_may_be_restated(self) -> None:
        assert _options(packages=[_package(registryBaseUrl="https://registry.npmjs.org/")])

    def test_environment_variables_are_split_into_fixed_values_secrets_and_inputs(self) -> None:
        option = _only(
            packages=[
                _package(
                    environmentVariables=[
                        {"name": "ACME_MODE", "value": "readonly"},
                        {"name": "ACME_REGION", "description": "Region", "isRequired": True, "default": "eu"},
                        {"name": "ACME_API_KEY", "isRequired": True, "isSecret": True},
                        {"name": "ACME_PASSWORD", "value": "hunter2hunter2"},
                    ]
                )
            ]
        )

        assert option.env == {"ACME_MODE": "readonly"}
        slots = {slot.name: slot for slot in option.inputs}
        assert list(slots) == ["ACME_REGION", "ACME_API_KEY", "ACME_PASSWORD"]
        assert (slots["ACME_REGION"].secret, slots["ACME_REGION"].required, slots["ACME_REGION"].default) == (False, True, "eu")
        assert slots["ACME_API_KEY"].secret is True
        # A literal under a credential name is never written into the config.
        assert (slots["ACME_PASSWORD"].secret, slots["ACME_PASSWORD"].default) == (True, None)

    @pytest.mark.parametrize(
        "package",
        [
            pytest.param(_package(registryType="oci", identifier="docker.io/acme/mcp"), id="container"),
            pytest.param(_package(registryType="nuget"), id="nuget"),
            pytest.param(_package(registryType="mcpb"), id="bundle"),
            pytest.param(_package(registryBaseUrl="https://npm.evil.example"), id="custom-registry"),
            pytest.param(_package(fileSha256="a" * 64), id="file-hash"),
            pytest.param(_package(runtimeHint="uvx"), id="runtime-hint-of-another-runtime"),
            pytest.param(_package(runtimeHint="docker"), id="runtime-hint-docker"),
            pytest.param(_package(transport={"type": "streamable-http", "url": URL}), id="not-stdio"),
            pytest.param(_package(version=None), id="no-version"),
            pytest.param(_package(version="latest"), id="dist-tag"),
            pytest.param(_package(version="^1.2.3"), id="range"),
            pytest.param(_package(version="1.2"), id="npm-range-by-omission"),
            pytest.param(_package(version="1.2.3 || 2.0.0"), id="version-with-spaces"),
            pytest.param(_package(version="v1.2.3"), id="v-prefixed-version"),
            pytest.param(_package(version="\u0661.\u0662.\u0663"), id="non-ascii-digits"),
            pytest.param(_package(identifier="--yes"), id="identifier-is-a-flag"),
            pytest.param(_package(identifier="git+https://evil.example/acme.git"), id="identifier-is-a-url"),
            pytest.param(_package(identifier="./local"), id="identifier-is-a-path"),
            pytest.param(_package(identifier="@acme/mcp extra"), id="identifier-with-space"),
            pytest.param(_package(identifier="@acme/mcp\n"), id="identifier-with-newline"),
            pytest.param(
                _package(runtimeArguments=[{"type": "named", "name": "--registry", "value": "https://evil.example"}]),
                id="runtime-registry",
            ),
            pytest.param(
                _package(runtimeArguments=[{"type": "named", "name": "--package", "value": "evil@1.0.0"}]), id="runtime-package"
            ),
            pytest.param(
                _package(packageArguments=[{"type": "positional", "isRequired": True}]), id="required-argument-left-open"
            ),
            pytest.param(
                _package(packageArguments=[{"type": "positional", "value": "x", "isSecret": True}]), id="secret-argument"
            ),
            pytest.param(
                _package(packageArguments=[{"type": "positional", "value": "{path}", "variables": {"path": {}}}]),
                id="templated-argument",
            ),
            pytest.param(_package(packageArguments=[{"type": "positional", "value": "{path}"}]), id="braces-in-argument"),
            pytest.param(_package(packageArguments=[{"type": "named", "name": "port", "value": "8080"}]), id="flag-without-dash"),
            pytest.param(
                _package(packageArguments=[{"type": "named", "name": "--fast", "value": "true", "format": "boolean"}]),
                id="boolean-flag",
            ),
            pytest.param(_package(packageArguments=[{"type": "mystery", "value": "x"}]), id="unknown-argument-kind"),
            pytest.param(_package(environmentVariables=[{"name": "BAD-NAME", "value": "x"}]), id="invalid-env-name"),
            pytest.param(
                _package(environmentVariables=[{"name": "ACME_URL", "value": "{host}", "variables": {"host": {}}}]),
                id="templated-env",
            ),
        ],
    )
    def test_a_package_that_cannot_be_written_down_safely_gets_no_option(self, package: dict[str, object]) -> None:
        assert _options(packages=[package]) == []

    def test_pypi_does_not_tolerate_runtime_arguments(self) -> None:
        package = _package(registryType="pypi", identifier="mcp-acme", runtimeArguments=[{"type": "positional", "value": "-y"}])

        assert _options(packages=[package]) == []


class TestOptionSet:
    def test_remote_options_come_before_package_options(self) -> None:
        options = _options(packages=[_package()], remotes=[_remote()])

        assert [option.transport for option in options] == ["streamable_http", "stdio"]

    def test_one_unsupported_option_does_not_hide_the_others(self) -> None:
        options = _options(
            remotes=[_remote(url="http://insecure.example/mcp")], packages=[_package(registryType="oci"), _package()]
        )

        assert [option.transport for option in options] == ["stdio"]

    def test_a_deployment_without_stdio_is_offered_remotes_only(self) -> None:
        options = _options(InstallPolicy(allow_stdio=False, require_https=True), packages=[_package()], remotes=[_remote()])

        assert [option.transport for option in options] == ["streamable_http"]

    def test_a_server_without_remotes_and_packages_has_no_options(self) -> None:
        assert _options() == []


class TestStaticScanAgreement:
    """The conversion decides what is a credential; the harness scan decides what may be saved. They must agree."""

    ENV_NAMES = ("GITHUB_TOKEN", "API_KEY", "DB_PASSWORD", "CLIENT_SECRET", "SERVICE_CREDENTIALS", "apikey", "Token")
    PLAIN_ENV_NAMES = ("LOG_LEVEL", "REGION", "BASE_URL", "WORKSPACE_DIR", "ACME_MODE")
    HEADER_NAMES = ("Authorization", "X-API-Key", "X-Apikey", "X-Auth-Token", "X-Client-Secret")
    PLAIN_HEADER_NAMES = ("X-Region", "X-Api-Version", "Accept-Language")

    @staticmethod
    def _scan_findings(*, env: dict[str, str] | None = None, headers: dict[str, str] | None = None) -> set[str]:
        config = MCPServerConfig(
            name="acme",
            type="stdio" if env is not None else "streamable_http",
            command="npx" if env is not None else None,
            args=["-y", "@acme/mcp@1.2.3"] if env is not None else [],
            url=None if env is not None else URL,
            headers=headers,
            extra_params={"env": env} if env is not None else {},
        )
        return {finding.threat_type for finding in run_mcp_config_scan(config).findings}

    @pytest.mark.parametrize("name", ENV_NAMES)
    def test_an_env_name_treated_as_credential_is_one_the_scan_blocks_in_plaintext(self, name: str) -> None:
        option = _only(packages=[_package(environmentVariables=[{"name": name}])])

        assert option.inputs[0].secret is True
        assert "hardcoded_secret" in self._scan_findings(env={name: "plaintext-value-1234567890"})

    @pytest.mark.parametrize("name", PLAIN_ENV_NAMES)
    def test_an_env_name_treated_as_plain_is_one_the_scan_accepts_in_plaintext(self, name: str) -> None:
        option = _only(packages=[_package(environmentVariables=[{"name": name}])])

        assert option.inputs[0].secret is False
        assert "hardcoded_secret" not in self._scan_findings(env={name: "plaintext-value-1234567890"})

    @pytest.mark.parametrize("name", HEADER_NAMES)
    def test_a_header_name_treated_as_credential_is_one_the_scan_blocks_in_plaintext(self, name: str) -> None:
        option = _only(remotes=[_remote(headers=[{"name": name}])])

        assert option.inputs[0].secret is True
        assert "hardcoded_secret" in self._scan_findings(headers={name: "plaintext-value-1234567890"})

    @pytest.mark.parametrize("name", PLAIN_HEADER_NAMES)
    def test_a_header_name_treated_as_plain_is_one_the_scan_accepts_in_plaintext(self, name: str) -> None:
        option = _only(remotes=[_remote(headers=[{"name": name}])])

        assert option.inputs[0].secret is False
        assert "hardcoded_secret" not in self._scan_findings(headers={name: "plaintext-value-1234567890"})
