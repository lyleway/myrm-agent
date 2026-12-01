"""Which commands the bash tool runs in Python and which in a shell, on a hand-labelled set of commands.

The route is decided from the syntax tree, never from line counts or keywords in the text: a shell command that
mentions ``await`` or ``import`` in a string stays shell, and a one-line ``print(1)`` is Python. The set covers the
shell words that also parse as Python, everyday shell, PowerShell, Python of every statement kind, Python that does
not parse, Python in a ``python -c`` or heredoc wrapper and the commands that hold such a program among other
statements, and three commands whose route is wrong by construction (``DOCUMENTED_LIMITS``). It is the specification
of the router: a change that moves any row has to say why.
"""

from __future__ import annotations

import pytest

from myrm_agent_harness.toolkits.code_execution.code_detector import runs_as_python
from myrm_agent_harness.toolkits.code_execution.security.shell_command_analyzer import analyze_command


def _route(command: str) -> str:
    """The route the executor takes: it strips the text and unwraps one Markdown fence first.

    A command read as Python never reaches a shell: the executor runs it in the wrapper, or refuses it when a ``cd`` in
    front of it leaves the workspace root.
    """
    return "python" if runs_as_python(command) else "shell"


# Valid Python expressions, yet nothing in them is something a shell line cannot be.
SHELL_WORDS_THAT_PARSE_AS_PYTHON: list[tuple[str, str]] = [
    ("ls", "bare word"),
    ("pwd", "bare word"),
    ("ls -la", "BinOp"),
    ("ls -l | head", "BinOp |"),
    ("ls | wc -l", "BinOp"),
    ("df -h", "BinOp"),
    ("true", "bare word"),
    ("FOO=bar", "assign name"),
    ('X="a b"', "assign const"),
    ("OUT=result.txt", "assign attribute"),
    ("FLAGS=-la", "assign unary minus"),
    ("RATIO=3/4", "assign BinOp"),
    ("LIST=[1,2]", "assign list"),
    ("# list files\nls -la", "comment + BinOp"),
    ("uname -a", "BinOp"),
    ("echo", "bare word"),
    ("whoami", "bare word"),
    ("pwd\nls -la", "two bare statements"),
]

ORDINARY_SHELL: list[tuple[str, str]] = [
    ("echo hello", ""),
    ("cat app.log | grep ERROR | wc -l", ""),
    ('grep -rn "await" src/', "word await in a string"),
    ('grep -n "async for" app.py', "async for in a string"),
    ('grep -rn "import os" .', "import in a string"),
    ("for i in 1 2 3; do echo $i; done", ""),
    ("for f in *.py\ndo\n  wc -l $f\ndone", ""),
    ("if [ -f app.py ]; then echo yes; fi", ""),
    ("while read l; do echo $l; done < app.log", ""),
    ("cat > config.ini <<'EOF'\n[server]\nport=8080\nEOF", "heredoc to cat"),
    ("python3 script.py", ""),
    ("python -m pytest -q", ""),
    ("pip install requests", ""),
    ("cd proj && make test", ""),
    ("git status && git diff --stat", ""),
    ("curl -s http://localhost:8080/hello.txt", ""),
    ("awk '{print $1}' app.log | sort | uniq -c", ""),
    ("sed -n '7p' notes.txt", ""),
    ("f() { echo hi; }\nf", "function def"),
    ("export MODE=fast && echo $MODE", ""),
    ("echo \"print('hello')\"", "python text in a shell string"),
    ("printf 'import os\\nprint(1)\\n' > t.py", ""),
    ("which python3", ""),
    ("time ls", ""),
    ("test -f app.py && echo ok", ""),
    ("[ -d proj ] && ls proj", ""),
    ("tar -czf out.tgz proj/", ""),
    ("find . -name '*.py' -print0 | xargs -0 wc -l", ""),
    ("docker build -t app .", ""),
    ("npm test", ""),
    ("make", ""),
    ("sleep 5", ""),
    ("echo $((1+2))", ""),
    ("(cd proj && ls)", ""),
    ("head -n 5 file", ""),
    ("date +%s", ""),
    ("ps aux | grep python", ""),
    ("echo a | tr a-z A-Z", ""),
    ("import -window root shot.png", "ImageMagick with flags"),
]

# A Python program that is not the whole command: the wrapper would drop every other word, so a shell runs it.
PYTHON_AMONG_SHELL: list[tuple[str, str]] = [
    ('python3 -c "print(1)" && echo done', "statement after"),
    ('echo go && python3 -c "print(1)"', "statement before"),
    ('python3 -c "print(1)" | tr a-z A-Z', "pipe"),
    ('python3 -c "print(1)" > out.txt', "redirect"),
    ("python3 -c 'print(1)' arg", "argument"),
    ('PYTHONPATH=. python3 -c "print(1)"', "environment prefix"),
    ('/usr/bin/python3 -c "print(1)"', "path-spelled interpreter"),
    ('uv run python -c "print(1)"', "wrapped interpreter"),
    ('time python3 -c "print(1)"', "wrapped interpreter"),
    ('python3 -u -c "print(1)"', "flag before -c"),
    ("python3 -c 'import os; print(os.environ[\"HOME\"])' | head", "pipe after a quoted payload"),
    ("python3 -c \"print('$HOME')\"", "payload the shell expands"),
    ('cd /workspace || python3 -c "print(1)"', "behind ||: runs only when the cd failed"),
    ('cd ~ && python3 -c "print(1)"', "cd target the shell expands"),
    ('cd proj* && python3 -c "print(1)"', "cd target the shell globs"),
    ("python3 - <<'EOF'\nprint(1)\nEOF\necho done", "statement after a heredoc"),
    ("cat > job.py <<'EOF'\nprint(1)\nEOF\npython3 other.py", "runs another file"),
    ('grep -rn "python3 -c" docs/', "mention"),
    ('grep -rn "from skills.x_skill import" .', "skill import in a string"),
    ("printf 'from skills.x_skill import y\\ny()' | python3 -", "skill import fed through a pipe"),
    ("cat > notes.txt <<'EOF'\nfrom skills.x_skill import y\nEOF", "skill import in a text file"),
]

PYTHON_IN_A_WRAPPER: list[tuple[str, str]] = [
    ('python3 -c "print(1)"', ""),
    ("python -c 'print(1)'", ""),
    ('python3 -c "print(1)" 2>&1', "stderr merge"),
    ('python3 -c "print(1)";', "closing semicolon"),
    ('cd proj && python3 -c "print(1)"', "after cd: the wrapper, or a refusal when the cd leaves the root"),
    ('cd /workspace 2>/dev/null || cd .; python3 -c "print(1)"', "after a fallback cd"),
    ("python3 - <<'EOF'\nprint(1)\nEOF", "stdin heredoc"),
    ("python3 <<EOF\nprint(1)\nEOF", "heredoc without the dash"),
    ("cat > job.py <<'EOF'\nprint(1)\nEOF", "file heredoc, nothing runs it"),
    ("cat > job.py <<'EOF'\nprint(1)\nEOF\npython3 job.py", "file heredoc, then the same file"),
]

POWERSHELL: list[tuple[str, str]] = [
    ("Get-ChildItem -Recurse | Where-Object { $_.Length -gt 1MB }", "PowerShell"),
    ('Write-Host "hi"', "PowerShell"),
    ('$env:FOO = "bar"', "PowerShell"),
    ("dir", "PowerShell"),
    ("Get-Date", "PowerShell BinOp"),
    ('Write-Host("hi")', "PowerShell, parses as BinOp(Name - Call)"),
]

PYTHON_BY_CONSTRUCTION: list[tuple[str, str]] = [
    ("resp = requests.post(url, json=payload)", "assignment from a call, nothing else"),
    ('print("hello")', ""),
    ("print(1+1)", ""),
    ("import os\nprint(os.listdir('.'))", ""),
    ("import sys\nx_state = 41\nprint('set', x_state)", ""),
    ("x_state = 41\nprint('set', x_state)", ""),
    ("d = {'a': 1}\nprint(d)", ""),
    ("def f(x):\n    return x*2\nprint(f(3))", ""),
    ("class A:\n    pass\nprint(A())", ""),
    ("for i in range(3):\n    print(i)", ""),
    ("with open('a.txt') as f:\n    print(f.read())", ""),
    ("try:\n    1/0\nexcept ZeroDivisionError:\n    print('z')", ""),
    ("if True:\n    print(1)", ""),
    ("x = [i*i for i in range(5)]\nprint(x)", ""),
    ('print(f"[RESULT] {1+2}")', ""),
    ("import asyncio\nasync def main():\n    print(1)\nasyncio.run(main())", ""),
    ("result = await call_a()\nprint(result)", "top-level await"),
    ("a, b = await asyncio.gather(call_a(), call_b())\nprint(a, b)", "top-level await"),
    ("import json; print(json.dumps({}))", "semicolon"),
    ("df = pd.read_csv('a.csv')\nprint(df.head())", ""),
    ("df.groupby('region').sum()", "call statement"),
    ("os.system('ls')", "call statement"),
    ("x: int = 5\nprint(x)", ""),
    ("@decorator\ndef f(): pass", ""),
    ("from collections import Counter\nprint(Counter('aab'))", ""),
    ("import os", "bare import"),
    ("data = json.loads(open('orders.json').read())\nprint(len(data))", ""),
    ("match x:\n    case 1:\n        print(1)", ""),
    ("print('a')\r\nprint('b')\r\n", "CRLF"),
    ('print("你好")', "unicode"),
    ("# compute\nimport statistics\nprint(statistics.mean([1,2,3]))", ""),
    ("async def main():\n    pass\nasyncio.run(main())", ""),
    (
        'from skills.mcp_kubernetes_skill import list_pods\nimport asyncio\nasync def main():\n    r = await list_pods()\n    print(f"[RESULT] {r}")\nasyncio.run(main())',
        "skill PTC",
    ),
    ('print("""multi\nline""")', ""),
    ("s = '''\nhello\n'''\nprint(s)", ""),
    ("assert 1 == 1", ""),
    ("x = r'\\d+'\nprint(x)", "invalid-escape SyntaxWarning source"),
]

# Text that opens like Python: the interpreter's SyntaxError tells the model more than a shell's "command not found".
PYTHON_THAT_DOES_NOT_PARSE: list[tuple[str, str]] = [
    ("import os\nprint(os.listdir('.')", "typo, starts with keyword"),
    (
        "from skills.mcp_kubernetes_skill import list_pods, describe_pod if False else c",
        "typo import, starts with keyword",
    ),
]

# Routes that are wrong by construction, pinned as they are so a change to them is deliberate.
# ``DOCUMENTED_LIMITS[i]`` is (command, the route it takes, why that is wrong).
DOCUMENTED_LIMITS: list[tuple[str, str, str]] = [
    (
        "x = 41\nprint('set', x_state",
        "shell",
        "Python that does not parse and does not open with import, from, def or class: the shell reports the error",
    ),
    ('echo("hi")', "python", "valid PowerShell call syntax, but it parses as a Python call statement"),
    ("import screenshot.png", "python", "an ImageMagick `import file` command, but it parses as a Python import"),
]


@pytest.mark.parametrize(
    ("command", "note"),
    SHELL_WORDS_THAT_PARSE_AS_PYTHON + ORDINARY_SHELL + PYTHON_AMONG_SHELL + POWERSHELL,
)
def test_a_shell_command_runs_in_a_shell(command: str, note: str) -> None:
    assert _route(command) == "shell", note


@pytest.mark.parametrize(
    ("command", "note"),
    PYTHON_BY_CONSTRUCTION + PYTHON_IN_A_WRAPPER + PYTHON_THAT_DOES_NOT_PARSE,
)
def test_python_runs_in_the_wrapper(command: str, note: str) -> None:
    assert _route(command) == "python", note


@pytest.mark.parametrize(("command", "route", "reason"), DOCUMENTED_LIMITS)
def test_a_documented_limit_keeps_its_route(command: str, route: str, reason: str) -> None:
    assert _route(command) == route, reason


def _refused_as_inline_python(command: str) -> bool:
    """Whether the analyzer refuses *command* for the ``python -c`` it starts."""
    return any(t.detail.startswith("Python inline execution") for t in analyze_command(command))


@pytest.mark.parametrize(("command", "note"), [row for row in PYTHON_AMONG_SHELL if "-c" in row[0]])
def test_the_rule_refuses_every_python_c_the_router_leaves_to_a_shell_unless_it_is_only_mentioned(
    command: str, note: str
) -> None:
    """What the router declines is judged from its words: a ``python -c`` that runs is refused, a mention is not."""
    assert _refused_as_inline_python(command) is (note != "mention")


@pytest.mark.parametrize(("command", "note"), [row for row in PYTHON_IN_A_WRAPPER if "-c" in row[0]])
def test_every_python_c_the_router_takes_is_one_the_rule_would_refuse_beside_other_commands(
    command: str, note: str
) -> None:
    """Router and rule agree on what a ``python -c`` is: nothing the router runs in the wrapper is invisible to the rule."""
    assert _refused_as_inline_python(command), note
