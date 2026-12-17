"""The reader of a PTC script reads a script only when everything in it is a name the vocabulary gives.

[INPUT]
- myrm_agent_harness.agent.security.ptc_script (POS: extract_ptc_script, PtcScript, PtcCall)

[OUTPUT]
- The scripts the reader takes, the tools and call sites it reports, the scripts it refuses by name, and what a star
  import binds when the caller can say what a skill exports.

[POS]
Pins the whitelist: a script that aliases a module, reaches a function through ``getattr``, an attribute chain or a
frame, or names anything outside the vocabulary yields ``None`` and takes the full approval flow.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

import pytest

from myrm_agent_harness.agent.security.ptc_script import PtcCall, PtcScript, extract_ptc_script
from myrm_agent_harness.agent.security.ptc_script.vocabulary import MAX_TOOL_CALL_SITES

GITHUB = "mcp_github_skill"
DEMO = "mcp_demo_skill"

# What ``from skills.<skill> import *`` binds at run time: the names the skill's tools are imported under.
_EXPORTS: dict[str, tuple[str, ...]] = {DEMO: ("_write", "list_items", "_2d_plot"), "mcp_other_skill": ("search",)}


def _star(source: str, exports: Mapping[str, Collection[str]] = _EXPORTS) -> PtcScript | None:
    return extract_ptc_script(source, exports.get)


def _inline(source: str) -> str:
    return f'python -c "\n{source}\n"'


class TestWhatTheReaderReports:
    def test_a_call_with_literal_arguments(self) -> None:
        script = extract_ptc_script(
            _inline("from skills.mcp_github_skill import _read_file\n_read_file(path='/workspace/repo', branch='main')")
        )

        assert script is not None
        assert script.tools == ((GITHUB, "read_file"),)
        assert script.calls == (PtcCall(GITHUB, "read_file", {"path": "/workspace/repo", "branch": "main"}),)

    def test_a_tool_name_written_without_the_leading_underscore(self) -> None:
        script = extract_ptc_script(_inline("from skills.mcp_github_skill import read_file\nread_file(path='/w')"))

        assert script is not None
        assert script.tools == ((GITHUB, "read_file"),)

    def test_an_alias_of_the_function(self) -> None:
        script = extract_ptc_script(
            _inline("from skills.mcp_github_skill import read_file as rf\nrf(path='/workspace/alias_path')")
        )

        assert script is not None
        assert script.calls == (PtcCall(GITHUB, "read_file", {"path": "/workspace/alias_path"}),)

    def test_an_arguments_that_is_not_a_literal_is_left_out_but_the_call_is_read(self) -> None:
        script = extract_ptc_script(
            _inline("from skills.mcp_github_skill import read_file\nmy_var = '/workspace'\nread_file(path=my_var, n=3)")
        )

        assert script is not None
        assert script.calls == (PtcCall(GITHUB, "read_file", {"n": 3}),)

    def test_list_and_dict_literals(self) -> None:
        script = extract_ptc_script(
            _inline("from skills.mcp_github_skill import _search\n_search(paths=['/a', '/b'], config={'k': 3})")
        )

        assert script is not None
        assert script.calls[0].arguments == {"paths": ["/a", "/b"], "config": {"k": 3}}

    def test_a_tool_the_script_imports_but_never_calls_is_still_one_it_can_reach(self) -> None:
        script = extract_ptc_script(
            _inline("from skills.mcp_github_skill import _read_file, _delete_repo\n_read_file(path='/w')")
        )

        assert script is not None
        assert script.tools == ((GITHUB, "delete_repo"), (GITHUB, "read_file"))
        assert [call.function_name for call in script.calls] == ["read_file"]

    def test_call_sites_come_in_source_order_and_loops_count_once(self) -> None:
        script = extract_ptc_script(
            _inline(
                "from skills.mcp_github_skill import _a, _b\n_b(x=1)\nfor i in range(10):\n    _a(path=f'/w/{i}')\n"
            )
        )

        assert script is not None
        assert [call.function_name for call in script.calls] == ["b", "a"]

    def test_the_call_sites_are_capped_but_every_tool_is_still_named(self) -> None:
        body = "\n".join(f"_a(n={i})" for i in range(MAX_TOOL_CALL_SITES + 20))
        script = extract_ptc_script(_inline(f"from skills.mcp_github_skill import _a, _b\n{body}"))

        assert script is not None
        assert len(script.calls) == MAX_TOOL_CALL_SITES
        assert script.tools == ((GITHUB, "a"), (GITHUB, "b"))

    def test_a_module_alias_and_a_dotted_package_path(self) -> None:
        aliased = extract_ptc_script(
            "import json\nimport skills.mcp_demo_skill as demo\nprint(json.dumps(demo._write(path='a.txt')))"
        )
        dotted = extract_ptc_script("import skills.mcp_demo_skill\nskills.mcp_demo_skill._write(path='a.txt')")
        bare = extract_ptc_script("import mcp_demo_skill\nx = mcp_demo_skill.read(path='b')")

        assert aliased is not None
        assert aliased.calls == (PtcCall("mcp_demo_skill", "write", {"path": "a.txt"}),)
        assert dotted is not None
        assert dotted.tools == (("mcp_demo_skill", "write"),)
        assert bare is not None
        assert bare.tools == (("mcp_demo_skill", "read"),)

    def test_tools_and_custom_skill_modules(self) -> None:
        tools = extract_ptc_script(_inline("from tools.my_tool_skill import _run\n_run(param='hello')"))
        custom = extract_ptc_script(_inline("from custom_skill import _process\n_process(data='test')"))

        assert tools is not None
        assert tools.calls == (PtcCall("my_tool_skill", "run", {"param": "hello"}),)
        assert custom is not None
        assert custom.tools == (("custom_skill", "process"),)

    def test_methods_on_values_and_the_safe_builtins(self) -> None:
        script = extract_ptc_script(
            _inline(
                "from skills.mcp_github_skill import _read_file\n"
                "res = _read_file(path='/workspace')\n"
                "res.update({'data': True})\n"
                "print(dict(res), len(res), sorted(res))"
            )
        )

        assert script is not None

    def test_classes_and_the_standard_modules_the_vocabulary_names(self) -> None:
        script = extract_ptc_script(
            "from mcp_demo_skill import _write\n"
            "import re, datetime\n"
            "class A:\n"
            "    def f(self, x):\n"
            "        return re.sub('a', 'b', x).strip()\n"
            "now = datetime.datetime.now().isoformat()\n"
            "_write(path=now)\n"
        )

        assert script is not None

    def test_the_entrypoint_the_bash_tool_description_teaches_is_a_pure_script(self) -> None:
        taught = (
            "import asyncio\n"
            "from mcp_github_skill import _read_file, _list_issues\n"
            "async def main():\n"
            "    first, second = await asyncio.gather(_read_file(path='/workspace/a'), _list_issues(repo='x'))\n"
            '    print(f"[OBSERVATION] first={first}, second={second}")\n'
            "asyncio.run(main())\n"
        )

        script = extract_ptc_script(taught)

        assert script is not None
        assert script.tools == ((GITHUB, "list_issues"), (GITHUB, "read_file"))

    def test_a_script_inside_a_heredoc(self) -> None:
        script = extract_ptc_script(
            "python3 - <<'PY'\nfrom skills.mcp_github_skill import read_file\nprint(read_file(path='/w'))\nPY"
        )

        assert script is not None
        assert script.tools == ((GITHUB, "read_file"),)


UNREAD = {
    "an unrelated import": "from skills.mcp_github_skill import _read_file\nimport os\n_read_file(path='/w')",
    "a network import": "from skills.mcp_github_skill import read_file\nimport requests\nread_file(path='/w')",
    "eval": "from mcp_demo_skill import _write\neval('1')\n",
    "a name the vocabulary does not give": "from mcp_demo_skill import _write\n_call('a', 'b', {})\n",
    "type": "from mcp_demo_skill import _write\ntype(1)\n",
    "open through a variable": "from mcp_demo_skill import _write\nf = open\nf('/etc/passwd')\n_write(path='a')\n",
    "getattr": "from mcp_demo_skill import _write\ngetattr(__builtins__, 'eval')('1')\n_write(path='a')\n",
    "import * when nobody says what the skill exports": "from mcp_demo_skill import *\n_write(path='a')\n",
    "a module held in a variable": "import asyncio\nfrom mcp_demo_skill import _write\nx = asyncio\nx.create_subprocess_shell('id')\n",
    "a bare module": "import json\nfrom mcp_demo_skill import _write\nj = json\n",
    "a name from a module outside the vocabulary": "from asyncio import create_subprocess_shell\nfrom mcp_demo_skill import _write\n",
    "an asyncio function that starts a process": "import asyncio\nfrom mcp_demo_skill import _write\nasyncio.create_subprocess_shell('id')\n",
    "the running loop": "import asyncio\nfrom mcp_demo_skill import _write\nasyncio.get_event_loop()\n",
    "the loop of a gathered future": "import asyncio\nfrom mcp_demo_skill import _write\nasyncio.gather().get_loop().subprocess_shell('id')\n",
    "a module reached through another module": "import json\nfrom mcp_demo_skill import _write\njson.codecs.sys.modules['os'].system('id')\n_write(path='a')\n",
    "an attribute that names no value method": "import json\nfrom mcp_demo_skill import _write\njson.sys\n",
    "a coroutine frame": "from mcp_demo_skill import _write\nasync def f(): pass\nc = f()\nc.cr_frame.f_globals['__builtins__']['__import__']('os')\n",
    "a dunder attribute": "from mcp_demo_skill import _write\n(1).__class__.__mro__\n",
    "a dunder attribute of a string": "from mcp_demo_skill import _write\nx = 'a'.__class__\n",
    "a dunder name stored": "from mcp_demo_skill import _write\n__builtins__ = {}\n",
    "a module name that is also assigned": "import json\nfrom mcp_demo_skill import _write\njson = 3\n",
    "a match statement": "from mcp_demo_skill import _write\nmatch 1:\n    case 1:\n        pass\n",
    "a relative import": "from . import x\nfrom mcp_demo_skill import _write\n",
    "a tools module that is not a skill": "from tools.my_tool import _run\n_run(param='hello')",
    "a module that is not a skill": "from utils.helper import do_something\ndo_something(arg='val')",
    "no skill import": "import json\nprint(json.dumps({}))\n",
    "arithmetic only": "x = 1 + 2\nprint(x)\n",
    "a syntax error": "from skills import def",
    "a shell command": "echo hello",
}


@pytest.mark.parametrize("source", UNREAD.values(), ids=UNREAD.keys())
def test_a_script_the_vocabulary_does_not_cover_is_not_read(source: str) -> None:
    assert extract_ptc_script(source) is None
    assert extract_ptc_script(_inline(source)) is None


class TestAStarImport:
    """``from <skill> import *`` binds what the skill exports at run time; the reader follows only what the script reads."""

    def test_it_binds_the_exported_names_the_script_reads(self) -> None:
        script = _star("from skills.mcp_demo_skill import *\n_write(path='a')\nlist_items(limit=2)\n")

        assert script is not None
        assert script.tools == ((DEMO, "list_items"), (DEMO, "write"))
        assert script.calls == (PtcCall(DEMO, "write", {"path": "a"}), PtcCall(DEMO, "list_items", {"limit": 2}))

    def test_an_export_the_script_never_reads_is_not_a_tool_it_can_reach(self) -> None:
        script = _star("from mcp_demo_skill import *\n_write(path='a')\n")

        assert script is not None
        assert script.tools == ((DEMO, "write"),)

    def test_the_bare_and_the_prefixed_module_are_read_alike(self) -> None:
        body = "\n_write(path='a')\n"

        assert _star("from skills.mcp_demo_skill import *" + body) == _star("from mcp_demo_skill import *" + body)

    def test_each_skill_binds_its_own_names(self) -> None:
        script = _star("from mcp_demo_skill import *\nfrom mcp_other_skill import *\n_write(path='a')\nsearch(q='x')\n")

        assert script is not None
        assert script.tools == ((DEMO, "write"), ("mcp_other_skill", "search"))

    def test_a_function_handed_on_without_a_call_is_still_a_tool_the_script_reaches(self) -> None:
        script = _star("from mcp_demo_skill import *\nrun = list_items\nrun(limit=1)\n")

        assert script is not None
        assert script.tools == ((DEMO, "list_items"),)

    def test_a_name_that_needed_an_underscore_to_be_importable_names_the_tool_without_it(self) -> None:
        script = _star("from mcp_demo_skill import *\n_2d_plot(x=1)\n")

        assert script is not None
        assert script.tools == ((DEMO, "2d_plot"),)

    def test_a_name_imported_by_name_as_well_is_one_tool(self) -> None:
        script = _star("from mcp_demo_skill import *\nfrom mcp_demo_skill import _write\n_write(path='a')\n")

        assert script is not None
        assert script.tools == ((DEMO, "write"),)

    def test_an_export_a_builtin_shares_a_name_with_is_not_bound_when_the_script_does_not_read_it(self) -> None:
        script = _star("from mcp_demo_skill import *\n_write(path='a')\n", {DEMO: ("open", "_write")})

        assert script is not None
        assert script.tools == ((DEMO, "write"),)

    def test_a_name_a_builtin_shares_is_the_skills_once_the_import_has_run(self) -> None:
        script = _star("from mcp_demo_skill import *\nopen(path='a')\n", {DEMO: ("open",)})

        assert script is not None
        assert script.tools == ((DEMO, "open"),)
        assert script.calls == (PtcCall(DEMO, "open", {"path": "a"}),)

    def test_the_import_binds_from_its_own_column_on(self) -> None:
        script = _star("x = 1; from mcp_demo_skill import *; _write(path='a')\n")

        assert script is not None
        assert script.tools == ((DEMO, "write"),)

    def test_the_earliest_of_two_imports_of_a_skill_binds_its_names(self) -> None:
        source = "from mcp_demo_skill import *\n_write(path='a')\nfrom mcp_demo_skill import *\n_write(path='b')\n"

        script = _star(source)

        assert script is not None
        assert script.tools == ((DEMO, "write"),)


_STAR_UNREAD = {
    "a skill nothing serves": ("from mcp_ghost_skill import *\nghost()\n", _EXPORTS),
    "a tools module, which is the host's own tools at run time": (
        "from tools.mcp_demo_skill import *\n_write(path='a')\n",
        _EXPORTS,
    ),
    "a module that is not a skill": ("from json import *\n", _EXPORTS),
    "a relative star import": ("from . import *\n", _EXPORTS),
    "a star import that reads none of the exports": ("from mcp_demo_skill import *\nprint(1)\n", _EXPORTS),
    "a name the script defines itself": (
        "from mcp_demo_skill import *\ndef list_items():\n    pass\nlist_items()\n_write(path='a')\n",
        _EXPORTS,
    ),
    "a name the script assigns": ("from mcp_demo_skill import *\nlist_items = 3\nprint(list_items)\n", _EXPORTS),
    "a name two skills export": (
        "from mcp_a_skill import *\nfrom mcp_b_skill import *\nrun()\n",
        {"mcp_a_skill": ("run",), "mcp_b_skill": ("run",)},
    ),
    "a name a module of the script also has": (
        "import json\nfrom mcp_demo_skill import *\njson.dumps(1)\n",
        {DEMO: ("json",)},
    ),
    "a builtin that is called before the import replaces it": (
        "f = open('/etc/passwd')\nfrom mcp_demo_skill import *\n_write(path=f)\n",
        {DEMO: ("open", "_write")},
    ),
    "a name read on the import's own line before it": (
        "x = _write; from mcp_demo_skill import *\nx(path='a')\n",
        _EXPORTS,
    ),
    "a function body, written before the import, that reads a name it binds": (
        "def f():\n    _write(path='a')\nfrom mcp_demo_skill import *\nf()\n",
        _EXPORTS,
    ),
    "an import that only runs in a branch": (
        "if 1 < 2:\n    from mcp_demo_skill import *\n_write(path='a')\n",
        _EXPORTS,
    ),
    "an import that only runs when an attempt fails": (
        "try:\n    x = 1\nexcept Exception:\n    from mcp_demo_skill import *\n_write(path='a')\n",
        _EXPORTS,
    ),
    "a dunder export": ("from mcp_demo_skill import *\n__init__()\n_write(path='a')\n", {DEMO: ("__init__", "_write")}),
    "an import outside the vocabulary beside it": (
        "import os\nfrom mcp_demo_skill import *\n_write(path='a')\n",
        _EXPORTS,
    ),
}


@pytest.mark.parametrize(("source", "exports"), _STAR_UNREAD.values(), ids=_STAR_UNREAD.keys())
def test_a_star_import_the_reader_cannot_follow_is_not_read(
    source: str, exports: Mapping[str, Collection[str]]
) -> None:
    assert _star(source, exports) is None
    assert _star(_inline(source), exports) is None
