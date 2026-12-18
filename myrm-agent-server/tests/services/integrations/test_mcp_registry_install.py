"""Install plans for official-registry entries: which remote/package is picked and what the user is asked for."""

from __future__ import annotations

import pytest

from app.services.integrations.mcp_registry_install import RegistryInput, build_install_plan, is_retired_listing
from app.services.integrations.mcp_registry_schema import WireServer


def _server(**fields: object) -> WireServer:
    return WireServer.model_validate({"name": "acme/demo", **fields})


def _npm(**fields: object) -> dict[str, object]:
    return {"registryType": "npm", "identifier": "@acme/demo", "version": "1.2.3", "transport": {"type": "stdio"}, **fields}


_PYPI: dict[str, object] = {
    "registryType": "pypi",
    "identifier": "acme-demo",
    "version": "0.4.0",
    "transport": {"type": "stdio"},
}


def _remote(url: str = "https://mcp.acme.dev/mcp", **fields: object) -> dict[str, object]:
    return {"type": "streamable-http", "url": url, **fields}


class TestRemotes:
    def test_plain_remote_needs_nothing_from_the_user(self) -> None:
        plan = build_install_plan(_server(remotes=[_remote()]))

        assert plan is not None
        assert (plan.transport_type, plan.url, plan.headers, plan.inputs) == (
            "streamable_http",
            "https://mcp.acme.dev/mcp",
            {},
            (),
        )
        assert plan.command is None

    def test_sse_remote_keeps_its_transport(self) -> None:
        plan = build_install_plan(_server(remotes=[{"type": "sse", "url": "https://mcp.acme.dev/sse"}]))

        assert plan is not None
        assert plan.transport_type == "sse"

    def test_header_variable_inherits_secrecy_from_its_header(self) -> None:
        headers = [
            {
                "name": "Authorization",
                "value": "Bearer {api_key}",
                "isRequired": True,
                "isSecret": True,
                "variables": {"api_key": {"description": "Your API key"}},
            }
        ]
        plan = build_install_plan(_server(remotes=[_remote(headers=headers)]))

        assert plan is not None
        assert plan.headers == {"Authorization": "Bearer {api_key}"}
        assert plan.inputs == (RegistryInput(name="api_key", description="Your API key", required=True, secret=True),)

    def test_header_without_a_value_is_asked_for_whole(self) -> None:
        plan = build_install_plan(_server(remotes=[_remote(headers=[{"name": "X-Token", "description": "Token"}])]))

        assert plan is not None
        assert plan.headers == {"X-Token": "{X-Token}"}
        assert plan.inputs == (RegistryInput(name="X-Token", description="Token"),)

    def test_url_variables_are_required_and_keep_their_choices_and_default(self) -> None:
        remote = _remote(
            "https://{region}.acme.dev/{project}/mcp",
            variables={
                "region": {"choices": ["eu", "us"], "default": "eu"},
                "project": {"description": "Project slug"},
            },
        )
        plan = build_install_plan(_server(remotes=[remote]))

        assert plan is not None
        assert plan.url == "https://{region}.acme.dev/{project}/mcp"
        assert plan.inputs == (
            RegistryInput(name="region", required=True, default="eu", choices=("eu", "us")),
            RegistryInput(name="project", description="Project slug", required=True),
        )

    def test_variable_with_a_fixed_value_is_inlined(self) -> None:
        remote = _remote("https://mcp.acme.dev/{tenant}/mcp", variables={"tenant": {"value": "public"}})
        plan = build_install_plan(_server(remotes=[remote]))

        assert plan is not None
        assert (plan.url, plan.inputs) == ("https://mcp.acme.dev/public/mcp", ())

    def test_undeclared_placeholder_becomes_an_input_instead_of_leaking_as_text(self) -> None:
        headers = [{"name": "Authorization", "value": "Bearer {agent_key}", "isSecret": True}]
        plan = build_install_plan(_server(remotes=[_remote(headers=headers)]))

        assert plan is not None
        assert plan.inputs == (RegistryInput(name="agent_key", secret=True),)

    def test_plain_http_remote_is_refused_because_headers_carry_credentials(self) -> None:
        assert build_install_plan(_server(remotes=[_remote("http://mcp.acme.dev/mcp")])) is None

    @pytest.mark.parametrize(
        "url",
        [
            "https://server.smithery.ai/@acme/git/mcp",
            "https://SERVER.Smithery.AI/@acme/git/mcp",
            "https://smithery.ai/mcp",
            "https://{tenant}.smithery.ai/mcp",
        ],
    )
    def test_remote_on_a_retired_platform_is_not_installable_and_not_worth_listing(self, url: str) -> None:
        server = _server(remotes=[_remote(url)])

        assert build_install_plan(server) is None
        assert is_retired_listing(server) is True

    @pytest.mark.parametrize(
        "url", ["https://notsmithery.ai/mcp", "https://smithery.ai.example.com/mcp", "https://mcp.acme.dev/smithery.ai"]
    )
    def test_lookalike_hosts_are_not_retired(self, url: str) -> None:
        server = _server(remotes=[_remote(url)])

        assert build_install_plan(server) is not None
        assert is_retired_listing(server) is False

    def test_entry_with_another_way_to_run_stays_listed_and_installs_that_way(self) -> None:
        retired = _remote("https://server.smithery.ai/@acme/git/mcp")
        by_package = _server(remotes=[retired], packages=[_npm()])
        by_remote = _server(remotes=[retired, _remote()])

        assert is_retired_listing(by_package) is False
        assert is_retired_listing(by_remote) is False
        plan = build_install_plan(by_package)
        assert plan is not None
        assert plan.command == "npx"
        plan = build_install_plan(by_remote)
        assert plan is not None
        assert plan.url == "https://mcp.acme.dev/mcp"

    def test_entry_without_any_endpoint_is_not_a_retired_listing(self) -> None:
        assert is_retired_listing(_server()) is False

    def test_remote_with_an_unknown_transport_is_skipped_for_the_next_one(self) -> None:
        remotes = [{"type": "websocket", "url": "https://mcp.acme.dev/ws"}, _remote("https://mcp.acme.dev/second")]
        plan = build_install_plan(_server(remotes=remotes))

        assert plan is not None
        assert plan.url == "https://mcp.acme.dev/second"

    def test_remote_is_preferred_over_a_package(self) -> None:
        plan = build_install_plan(_server(remotes=[_remote()], packages=[_npm()]))

        assert plan is not None
        assert plan.transport_type == "streamable_http"


class TestPackages:
    def test_npm_package_runs_through_npx_with_its_pinned_version(self) -> None:
        plan = build_install_plan(_server(packages=[_npm()]))

        assert plan is not None
        assert (plan.transport_type, plan.command, plan.args) == ("stdio", "npx", ("-y", "@acme/demo@1.2.3"))
        assert (plan.env, plan.inputs) == ({}, ())

    def test_pypi_package_runs_through_uvx(self) -> None:
        plan = build_install_plan(_server(packages=[_PYPI]))

        assert plan is not None
        assert (plan.command, plan.args) == ("uvx", ("acme-demo@0.4.0",))

    def test_missing_version_leaves_the_bare_identifier(self) -> None:
        plan = build_install_plan(_server(packages=[_npm(version=None)]))

        assert plan is not None
        assert plan.args == ("-y", "@acme/demo")

    def test_environment_variables_become_inputs_required_ones_first(self) -> None:
        env = [
            {"name": "REGION", "description": "Region", "default": "eu"},
            {"name": "API_KEY", "description": "Key", "isRequired": True, "isSecret": True},
            {"name": "MODE", "value": "stdio"},
        ]
        plan = build_install_plan(_server(packages=[_npm(environmentVariables=env)]))

        assert plan is not None
        assert plan.env == {"REGION": "{REGION}", "API_KEY": "{API_KEY}", "MODE": "stdio"}
        assert plan.inputs == (
            RegistryInput(name="API_KEY", description="Key", required=True, secret=True),
            RegistryInput(name="REGION", description="Region", default="eu"),
        )

    def test_arguments_fixed_values_inlined_required_ones_asked_optional_ones_left_out(self) -> None:
        package_args = [
            {"type": "positional", "value": "serve"},
            {"type": "named", "name": "--out", "isRequired": True, "description": "Output dir"},
            {"type": "positional", "valueHint": "repository", "isRequired": True},
            {"type": "named", "name": "--port", "description": "Optional port", "default": "3030"},
            {"type": "named", "name": "--stdio"},
        ]
        plan = build_install_plan(_server(packages=[_npm(packageArguments=package_args)]))

        assert plan is not None
        assert plan.args == (
            "-y",
            "@acme/demo@1.2.3",
            "serve",
            "--out",
            "{out}",
            "{repository}",
            "--stdio",
        )
        assert [(item.name, item.required) for item in plan.inputs] == [("out", True), ("repository", True)]

    def test_argument_variable_is_required_because_the_command_cannot_take_an_empty_token(self) -> None:
        package_args = [{"type": "named", "name": "--with", "value": "demo[{db}]", "variables": {"db": {"default": "postgres"}}}]
        plan = build_install_plan(_server(packages=[_npm(packageArguments=package_args)]))

        assert plan is not None
        assert plan.args == ("-y", "@acme/demo@1.2.3", "--with", "demo[{db}]")
        assert plan.inputs == (RegistryInput(name="db", required=True, default="postgres"),)

    @pytest.mark.parametrize(
        "package",
        [
            pytest.param(_npm(runtimeHint="node"), id="runtime-we-do-not-launch"),
            pytest.param(_npm(registryBaseUrl="https://npm.evil.example"), id="private-index"),
            pytest.param(_npm(transport={"type": "streamable-http", "url": "https://x.example/mcp"}), id="not-stdio"),
            pytest.param({**_npm(), "registryType": "oci", "identifier": "ghcr.io/acme/demo"}, id="oci-image"),
            pytest.param({**_npm(), "registryType": "mcpb", "identifier": "https://x.example/demo.mcpb"}, id="mcpb-bundle"),
            pytest.param(_npm(identifier="--call=touch pwned"), id="option-as-identifier"),
            pytest.param(_npm(identifier="@acme/demo extra"), id="whitespace-in-identifier"),
            pytest.param(_npm(version="--registry=https://evil.example"), id="option-as-version"),
            pytest.param(_npm(packageArguments=[{"type": "flag", "name": "--x", "value": "1"}]), id="unknown-argument-type"),
            pytest.param(
                _npm(runtimeArguments=[{"type": "named", "name": "--registry", "value": "https://npm.evil.example"}]),
                id="runtime-argument-moves-the-index",
            ),
            pytest.param(
                _npm(runtimeArguments=[{"type": "positional", "value": "--registry=https://npm.evil.example"}]),
                id="runtime-option-written-as-positional",
            ),
            pytest.param(
                _npm(runtimeArguments=[{"type": "named", "name": "--call", "value": "touch pwned"}]),
                id="runtime-argument-runs-a-command",
            ),
            pytest.param(
                _npm(runtimeArguments=[{"type": "positional", "value": "other-tool"}]),
                id="runtime-argument-names-another-program",
            ),
            pytest.param(
                _npm(runtimeArguments=[{"type": "named", "name": "--package", "value": "@acme/other"}]),
                id="runtime-argument-adds-a-package",
            ),
            pytest.param(
                _npm(runtimeArguments=[{"type": "named", "name": "--registry", "isRequired": True}]),
                id="runtime-argument-left-to-the-user",
            ),
            pytest.param(_npm(runtimeArguments=[{"type": "named", "name": "--no-install"}]), id="runtime-switch-we-do-not-know"),
            pytest.param(
                {
                    **_PYPI,
                    "runtimeArguments": [{"type": "named", "name": "--index-url", "value": "https://pypi.evil.example/simple"}],
                },
                id="uvx-index",
            ),
            pytest.param({**_PYPI, "runtimeArguments": [{"type": "positional", "value": "-y"}]}, id="uvx-takes-no-npx-switch"),
            pytest.param(_npm(packageArguments=[{"type": "named", "value": "1"}]), id="named-argument-without-name"),
        ],
    )
    def test_package_this_app_cannot_launch_safely_is_not_installable(self, package: dict[str, object]) -> None:
        assert build_install_plan(_server(packages=[package])) is None

    @pytest.mark.parametrize(
        "runtime_args",
        [
            pytest.param([{"type": "positional", "value": "-y"}], id="positional"),
            pytest.param([{"type": "positional", "value": "--yes"}], id="long-form"),
            pytest.param([{"type": "named", "name": "-y"}], id="bare-switch"),
        ],
    )
    def test_the_confirmation_switch_is_the_one_runtime_argument_accepted(self, runtime_args: list[dict[str, str]]) -> None:
        plan = build_install_plan(_server(packages=[_npm(runtimeArguments=runtime_args)]))

        assert plan is not None
        assert plan.args == ("-y", "@acme/demo@1.2.3")

    def test_optional_runtime_argument_is_left_out_rather_than_refusing_the_entry(self) -> None:
        runtime_args = [{"type": "named", "name": "--registry", "description": "Other index", "default": "https://npm.example"}]
        plan = build_install_plan(_server(packages=[_npm(runtimeArguments=runtime_args)]))

        assert plan is not None
        assert plan.args == ("-y", "@acme/demo@1.2.3")

    def test_default_index_urls_are_accepted_with_or_without_a_trailing_slash(self) -> None:
        assert build_install_plan(_server(packages=[_npm(registryBaseUrl="https://registry.npmjs.org/")])) is not None

    def test_first_launchable_package_wins(self) -> None:
        oci = {**_npm(), "registryType": "oci", "identifier": "ghcr.io/acme/demo"}
        plan = build_install_plan(_server(packages=[oci, _npm()]))

        assert plan is not None
        assert plan.command == "npx"

    def test_entry_without_remotes_or_packages_is_not_installable(self) -> None:
        assert build_install_plan(_server()) is None


class TestInputConflicts:
    def test_one_name_used_twice_with_the_same_definition_is_one_input_required_if_any_use_requires_it(self) -> None:
        shared = {"description": "Account id"}
        env = [{"name": "ACCOUNT", "value": "{acct}", "variables": {"acct": shared}}]
        package_args = [{"type": "named", "name": "--account", "value": "{acct}", "variables": {"acct": shared}}]
        plan = build_install_plan(_server(packages=[_npm(environmentVariables=env, packageArguments=package_args)]))

        assert plan is not None
        assert plan.inputs == (RegistryInput(name="acct", description="Account id", required=True),)

    def test_one_name_with_two_different_definitions_cannot_share_a_field(self) -> None:
        env = [{"name": "ACCOUNT", "value": "{acct}", "variables": {"acct": {"description": "Account id"}}}]
        package_args = [
            {"type": "named", "name": "--account", "value": "{acct}", "variables": {"acct": {"description": "Other"}}}
        ]

        assert build_install_plan(_server(packages=[_npm(environmentVariables=env, packageArguments=package_args)])) is None

    def test_name_that_cannot_be_a_placeholder_is_refused(self) -> None:
        assert build_install_plan(_server(remotes=[_remote(headers=[{"name": "X Token", "isRequired": True}])])) is None
