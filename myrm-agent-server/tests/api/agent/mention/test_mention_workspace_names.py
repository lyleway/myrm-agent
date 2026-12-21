"""The name the model reads for a workspace file or folder: its path inside the workspace, never the chip label.

[INPUT]
- app.services.agent.params.mention (POS: mention context builder)
- app.services.agent.params.mention.workspace_path (POS: workspace-relative naming)

[OUTPUT]
- Table cases of ``resolve_workspace_path`` and the names the assembled context gives workspace references: block
  ``path`` attributes, refusals and the omitted-references notice

[POS]
The page labels a workspace reference with ``@`` and its basename, so ``a/utils.py`` and ``b/utils.py`` share one label.
The model must tell them apart, in the block that carries a file and in the notice that lists the references a message
carried past its limit.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.services.agent.params import mention
from app.services.agent.params.mention.workspace_path import resolve_workspace_path
from app.services.agent.params.models import MentionReferenceRequest


def _file(path: str) -> MentionReferenceRequest:
    return MentionReferenceRequest(type="workspace_file", path=path, label=f"@{os.path.basename(path)}")


def _folder(path: str) -> MentionReferenceRequest:
    return MentionReferenceRequest(type="workspace_folder", path=path, label=f"@{os.path.basename(path)}")


@pytest.mark.parametrize(
    ("path", "name"),
    [
        (".", "."),
        ("a.txt", "a.txt"),
        ("a/b/c.txt", "a/b/c.txt"),
        ("./a//b.txt", "a/b.txt"),
        ("a/../b.txt", "b.txt"),
        ("a/", "a"),
    ],
)
def test_a_path_inside_the_workspace_is_named_relative_to_it(tmp_path: Path, path: str, name: str) -> None:
    workspace = tmp_path.resolve()

    absolute, relative = resolve_workspace_path(str(workspace), path)

    assert relative == name
    assert absolute == Path(os.path.normpath(workspace / path))


@pytest.mark.parametrize("path", ["../outside.txt", "a/../../outside.txt", "/etc/passwd", "a\0b"])
def test_a_path_that_leaves_the_workspace_is_refused(tmp_path: Path, path: str) -> None:
    with pytest.raises(ValueError, match=r"."):
        resolve_workspace_path(str(tmp_path.resolve()), path)


def test_a_link_out_of_the_workspace_is_refused(tmp_path: Path) -> None:
    workspace = tmp_path.resolve() / "ws"
    outside = tmp_path.resolve() / "outside"
    workspace.mkdir()
    outside.mkdir()
    (workspace / "escape").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match=r"."):
        resolve_workspace_path(str(workspace), "escape/secret.txt")


def test_a_link_inside_the_workspace_keeps_the_name_it_was_reached_by(tmp_path: Path) -> None:
    workspace = tmp_path.resolve()
    (workspace / "real").mkdir()
    (workspace / "alias").symlink_to(workspace / "real", target_is_directory=True)

    _absolute, relative = resolve_workspace_path(str(workspace), "alias/note.txt")

    assert relative == "alias/note.txt"


@pytest.mark.asyncio
async def test_two_files_that_share_a_basename_get_their_own_paths(tmp_path: Path) -> None:
    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "utils.py").write_text(f"# {folder} helpers", encoding="utf-8")

    context, _warnings, _tokens = await mention._build_mention_reference_context(
        [_file("a/utils.py"), _file("b/utils.py")], str(tmp_path)
    )

    assert 'path="a/utils.py" type="text">\n# a helpers' in context
    assert 'path="b/utils.py" type="text">\n# b helpers' in context
    assert "@utils.py" not in context


@pytest.mark.asyncio
async def test_a_line_range_keeps_the_path_of_its_file(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "utils.py").write_text("one\ntwo\nthree\n", encoding="utf-8")
    reference = MentionReferenceRequest(type="workspace_file", path="a/utils.py", label="@utils.py", start_line=2, end_line=3)

    context, _warnings, _tokens = await mention._build_mention_reference_context([reference], str(tmp_path))

    assert 'path="a/utils.py" type="text lines 2-3">\ntwo\nthree\n' in context


@pytest.mark.asyncio
async def test_folders_that_share_a_basename_get_their_own_paths(tmp_path: Path) -> None:
    (tmp_path / "src" / "lib").mkdir(parents=True)
    (tmp_path / "lib").mkdir()
    (tmp_path / "src" / "lib" / "inner.py").write_text("x", encoding="utf-8")
    (tmp_path / "lib" / "outer.py").write_text("x", encoding="utf-8")

    context, _warnings, _tokens = await mention._build_mention_reference_context(
        [_folder("src/lib"), _folder("lib")], str(tmp_path)
    )

    assert 'path="src/lib" type="folder-tree"' in context
    assert 'path="lib" type="folder-tree"' in context
    assert "@lib" not in context


@pytest.mark.asyncio
async def test_the_workspace_root_is_named_by_a_dot(tmp_path: Path) -> None:
    (tmp_path / "main.py").write_text("x", encoding="utf-8")

    context, _warnings, _tokens = await mention._build_mention_reference_context(
        [MentionReferenceRequest(type="workspace_folder", path=".", label="@folder:.")], str(tmp_path)
    )

    assert 'path="." type="folder-tree"' in context


@pytest.mark.asyncio
async def test_a_refusal_names_the_requested_path_not_the_label(tmp_path: Path) -> None:
    (tmp_path / "a").mkdir()
    refused = MentionReferenceRequest(type="workspace_file", path="../../etc/passwd", label="@passwd")

    context, _warnings, _tokens = await mention._build_mention_reference_context([refused, _file("a/gone.py")], str(tmp_path))

    assert '<mentioned_file path="../../etc/passwd" error="path outside workspace"/>' in context
    assert '<mentioned_file path="a/gone.py" error="file not found"/>' in context
    assert "@passwd" not in context


@pytest.mark.asyncio
async def test_references_past_the_limit_are_listed_by_their_own_relative_paths(tmp_path: Path) -> None:
    references = [_file(f"d{index:02d}/utils.py") for index in range(12)]
    for index in range(12):
        (tmp_path / f"d{index:02d}").mkdir()
        (tmp_path / f"d{index:02d}" / "utils.py").write_text("x", encoding="utf-8")

    context, warnings, _tokens = await mention._build_mention_reference_context(references, str(tmp_path))

    notice = context[context.index("<omitted_references") :]
    assert notice.count("\nd10/utils.py\n") == 1
    assert notice.count("\nd11/utils.py\n") == 1
    assert "@utils.py" not in context
    assert [warning.code for warning in warnings] == ["reference_limit"]


@pytest.mark.asyncio
async def test_the_omitted_notice_names_each_kind_of_reference_in_its_own_way(tmp_path: Path) -> None:
    (tmp_path / "docs").mkdir()
    filler = [
        MentionReferenceRequest(type="artifact_range", content="x", label="selection") for _ in range(mention._MENTION_MAX_FILES)
    ]
    omitted = [
        _folder("./docs/"),
        _file("../outside.txt"),
        MentionReferenceRequest(type="git_staged", label="@staged"),
        MentionReferenceRequest(type="workspace_file", label="@pathless"),
    ]

    context, _warnings, _tokens = await mention._build_mention_reference_context(filler + omitted, str(tmp_path))

    notice = context[context.index("<omitted_references") :]
    assert "\ndocs\n" in notice
    assert "\n../outside.txt\n" in notice
    assert "\n@staged\n" in notice
    assert "\n@pathless\n" in notice
