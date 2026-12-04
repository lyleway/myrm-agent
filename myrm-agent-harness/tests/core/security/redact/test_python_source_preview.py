"""The start line of a Python run masks the credentials that source code writes as string literals.

``command_preview`` reads a command: a credential-named option followed by its value, ``NAME=value``. Python source
holds five more shapes of a credential, and the shared redactor and the command rules read three of them already (a
dict literal, a keyword argument, a command line inside a string) beside the assignment to a name. The two they miss are
an argv list (``["curl", "--key", "x"]``) and an item assigned a literal (``os.environ["X_API_KEY"] = "x"``).
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.core.security.redact import command_preview, python_source_preview

_SECRET = "Zq9-synthetic-credential-5521"

_SHAPES = {
    "dict literal": f'headers = {{"x-api-key": "{_SECRET}"}}',
    "keyword argument": f'client = Client(api_key="{_SECRET}")',
    "command line inside a string": f'subprocess.run("curl --key {_SECRET} https://example.test", shell=True)',
    "assignment to a name": f'API_KEY = "{_SECRET}"',
    "argv list": f'subprocess.run(["curl", "--key", "{_SECRET}", "https://example.test"])',
    "environ item": f'os.environ["X_API_KEY"] = "{_SECRET}"',
    "environ item, single quotes": f"os.environ['X_PASSWORD'] = '{_SECRET}'",
}


@pytest.mark.parametrize("source", _SHAPES.values(), ids=_SHAPES.keys())
def test_no_shape_shows_the_credential(source: str) -> None:
    assert _SECRET not in python_source_preview(source, 500)


def test_an_argv_list_keeps_everything_but_the_value() -> None:
    preview = python_source_preview(_SHAPES["argv list"], 500)
    assert preview == 'subprocess.run(["curl", "--key", "***REDACTED***", "https://example.test"])'


@pytest.mark.parametrize(
    "source",
    [
        f"argv = ['curl', '--token', '{_SECRET}']",
        f'argv = ["curl", "--api-key",\n    "{_SECRET}"]',
        f'argv = ["curl", "--password" , f"{_SECRET}"]',
        f'argv = ["mysql", "--db-password", "{_SECRET}"]',
        f'headers["Authorization"] = "Bearer {_SECRET}"',
        f'config [ "db_password" ] = r"{_SECRET}"',
    ],
    ids=[
        "single-quotes",
        "value-on-the-next-line",
        "prefixed-literal",
        "prefixed-option",
        "header-item",
        "spaced-item",
    ],
)
def test_the_variants_of_both_shapes_are_masked(source: str) -> None:
    assert _SECRET not in python_source_preview(source, 500)


@pytest.mark.parametrize(
    "source",
    [
        'argv = ["sort", "--reverse", "2"]',
        'argv = ["xset", "--keyboard-layout", "us"]',
        'argv = ["curl", "--key", token]',
        'os.environ["PATH"] = "/usr/bin"',
        'os.environ["TOKEN_COUNT"] = "3"',
        'os.environ["X_API_KEY"] = os.environ["Y_API_KEY"]',
        'print("key", "value")',
    ],
    ids=[
        "other-option",
        "credential-word-inside-the-option",
        "value-is-a-name",
        "name-without-a-credential-word",
        "name-ends-in-count",
        "value-is-a-lookup",
        "plain-pair",
    ],
)
def test_what_names_no_credential_or_holds_no_literal_stays(source: str) -> None:
    assert python_source_preview(source, 500) == source


def test_the_command_rules_are_the_ones_command_preview_applies() -> None:
    """Source adds shapes; it takes none away: ``sort --key=2`` reads as it does in every other start line."""
    command = "sort --key=2 file.txt"
    assert python_source_preview(command, 500) == command_preview(command, 500) == "sort --key=***REDACTED*** file.txt"


def test_a_value_the_cut_would_split_is_masked_before_the_cut() -> None:
    """The literal starts at character 495 and the cut falls inside it: cut first, its quote would never close."""
    source = "x = 1\n" * 78 + f'os.environ["X_API_KEY"] = "{_SECRET}"\n' + "y = 2\n" * 40
    assert source.index(_SECRET) < 510 < source.index(_SECRET) + len(_SECRET)
    preview = python_source_preview(source, 510)
    assert preview.endswith("...")
    assert _SECRET[:6] not in preview
