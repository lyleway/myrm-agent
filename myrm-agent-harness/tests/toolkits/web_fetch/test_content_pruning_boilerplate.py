"""ContentPruningFilter 对模板块的判定：链接列表、页眉、SSR 重复副本，以及剪枝出错时的收敛"""

import pytest
from bs4 import Tag

from myrm_agent_harness.toolkits.web_fetch.processing.content_pruning import ContentPruningFilter

_ARTICLE = "<article><p>This is an important article. It contains a lot of very useful information.</p></article>"


def _prune(block: str) -> str:
    """正文文章旁放一个待判定的块，返回剪枝后的 HTML"""
    return "".join(ContentPruningFilter().filter_content(f"<html><body>{block}{_ARTICLE}</body></html>"))


def _story_links(count: int) -> str:
    return "".join(f'<a href="/{i}">Related story headline number {i}</a>' for i in range(count))


def test_a_block_made_only_of_links_outside_the_article_is_pruned() -> None:
    """三个以上的链接占满整块文字：那是导航，整块剪掉，正文保留"""
    kept = _prune(f"<div>{_story_links(4)}</div>")

    assert "important article" in kept
    assert "Related story" not in kept


def test_a_link_container_that_wraps_a_content_section_is_kept() -> None:
    """同样的链接块，里面含有 section 时容器装着正文区域，不能整块剪掉"""
    wrapped = "".join(f'<span><a href="/{i}">Related story headline number {i}</a></span>' for i in range(3))
    section = '<section><span><a href="/9">Fourth story headline</a></span></section>'

    assert "Related story" not in _prune(f"<div>{wrapped}</div>")
    assert "Related story" in _prune(f"<div>{wrapped}{section}</div>")


def test_two_short_links_with_no_prose_are_pruned_as_a_link_list() -> None:
    """链接不足三个时不走整块判定，由打分剪掉：一排纯链接的分数低于阈值"""
    kept = _prune('<div><a href="/1">Home</a><a href="/2">About</a></div>')

    assert "important article" in kept
    assert "Home" not in kept


@pytest.mark.parametrize(
    ("block", "needle"),
    [
        (
            '<div><a href="/1">Story link number one</a><a href="/2">Story link number two</a> and more words</div>',
            "Story link number one",
        ),
        (
            '<div><a href="/1">Story link number one</a><a href="/2">Story link number two</a>'
            " plus several more filler words</div>",
            "Story link number one",
        ),
        ('<div><a href="/1">A single link that is the whole block text</a></div>', "A single link"),
    ],
    ids=["links-with-a-little-prose", "links-with-more-prose", "a-single-link"],
)
def test_links_mixed_with_prose_or_a_single_link_are_not_a_link_list(block: str, needle: str) -> None:
    """链接旁有正文，或整块只有一个链接，都不是导航列表，保留"""
    assert needle in _prune(block)


def test_a_link_nested_in_a_sibling_makes_the_block_a_link_list() -> None:
    """链接藏在兄弟元素里也算链接：多出这一个链接，同样的块就从保留变成剪掉"""
    plain = '<div><a href="/1">Related story headline one</a><em>x</em></div>'
    nested = '<div><a href="/1">Related story headline one</a><em><a href="/2">x</a></em></div>'

    assert "Related story headline one" in _prune(plain)
    assert "Related story headline one" not in _prune(nested)


def test_a_site_header_is_pruned_but_the_headline_header_inside_the_article_is_kept() -> None:
    """页眉在文章外是站点横幅，剪掉；在文章内是标题区，保留"""
    html = (
        "<html><body><header>Site banner and tagline text</header>"
        "<article><header><h1>Article headline text here</h1></header>"
        f"<p>{'Body prose sentence. ' * 8}</p></article></body></html>"
    )

    kept = "".join(ContentPruningFilter().filter_content(html))

    assert "Article headline text here" in kept
    assert "Site banner" not in kept


def test_duplicate_ssr_variant_copies_keep_only_the_first() -> None:
    """服务端渲染为不同视口各出一份同样的内容：只留第一份，同一段文字不重复出现"""
    copy = '<div class="ssr-variant"><p>Shared rendered copy of the panel content text.</p></div>'

    kept = _prune(f"{copy}{copy}")

    assert kept.count("Shared rendered copy") == 1


def test_ssr_variant_copies_too_short_to_identify_are_all_kept() -> None:
    """文字不足十个字符的副本认不出是同一份，都保留"""
    kept = _prune('<div class="ssr-variant">tiny</div><div class="ssr-variant">tiny</div>')

    assert kept.count("tiny") == 2


def test_a_failure_while_pruning_yields_no_blocks_instead_of_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    """剪枝出错不向调用方抛异常，返回空块"""

    def fail(self: ContentPruningFilter, root: Tag) -> None:
        raise RuntimeError("scoring failed")

    monkeypatch.setattr(ContentPruningFilter, "_prune_tree", fail)

    assert ContentPruningFilter().filter_content(f"<html><body>{_ARTICLE}</body></html>") == []
