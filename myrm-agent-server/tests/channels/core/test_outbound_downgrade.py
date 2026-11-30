"""Tests for downgrade_components: components, quick replies and media fall back to text when a channel lacks them."""

from __future__ import annotations

import dataclasses
import logging

import pytest

from app.channels.core.outbound_prepare import downgrade_components
from app.channels.types import (
    METADATA_SYSTEM_LINKS_KEY,
    ActionButton,
    ChannelCapabilities,
    MediaAttachment,
    MediaType,
    OutboundMessage,
    QuickReply,
    SelectMenu,
    SelectOption,
)
from tests.channels.bus_testkit import FakeChannel, make_out


class TestDowngradeComponents:
    def test_no_components_returns_same(self) -> None:
        ch = FakeChannel()
        msg = make_out()
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert result is msg

    def test_buttons_kept_when_supported(self) -> None:
        ch = FakeChannel(caps=ChannelCapabilities(buttons=True))
        btn = ActionButton(label="OK", action_id="test:ok")
        msg = make_out(components=((btn,),))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert result is msg

    def test_callback_buttons_are_dropped_when_unsupported(self) -> None:
        """A button with only a callback id has no text form: no handler resolves a command made from it."""
        ch = FakeChannel(caps=ChannelCapabilities(buttons=False))
        btn = ActionButton(label="OK", action_id="test:ok")
        msg = make_out(content="Choose:", components=((btn,),))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert result.components == ()
        assert result.content == "Choose:"

    def test_link_button_beside_a_callback_button_keeps_only_the_link(self) -> None:
        ch = FakeChannel(caps=ChannelCapabilities(buttons=False))
        approve = ActionButton(label="Approve", action_id="approval:approve:r1")
        open_link = ActionButton(label="Open", action_id="artifact:open", url="https://example.com/a")
        msg = make_out(content="Review:", components=((approve, open_link),))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert result.components == ()
        assert result.content == "Review:\n\n• Open → https://example.com/a"

    def test_the_links_written_from_buttons_are_named_as_the_system_links_of_the_message(self) -> None:
        """The dead-link gate must tell the links the system wrote from the ones the reply cites."""
        first = ActionButton(label="Open", action_id="artifact:open", url="https://example.com/a")
        second = ActionButton(label="Docs", action_id="docs:open", url="https://example.com/b")
        msg = make_out(content="See https://cited.example.org/x", components=((first,), (second,)))
        result = downgrade_components(msg, ChannelCapabilities(buttons=False), channel_name="fake")
        assert result.metadata == {METADATA_SYSTEM_LINKS_KEY: ("https://example.com/a", "https://example.com/b")}
        assert "https://cited.example.org/x" in result.content

    def test_a_select_menu_row_written_as_text_names_the_links_of_its_buttons_too(self) -> None:
        link = ActionButton(label="Open", action_id="artifact:open", url="https://example.com/a")
        menu = SelectMenu(action_id="test:sel", placeholder="Pick", options=(SelectOption(label="A", value="a"),))
        msg = make_out(components=((menu, link),))
        result = downgrade_components(msg, ChannelCapabilities(buttons=True, select_menus=False), channel_name="fake")
        assert result.metadata == {METADATA_SYSTEM_LINKS_KEY: ("https://example.com/a",)}

    def test_links_named_by_an_earlier_downgrade_stay_named(self) -> None:
        link = ActionButton(label="Open", action_id="artifact:open", url="https://example.com/b")
        msg = make_out(components=((link,),))
        msg = dataclasses.replace(msg, metadata={"locale": "en", METADATA_SYSTEM_LINKS_KEY: ("https://example.com/a",)})
        result = downgrade_components(msg, ChannelCapabilities(buttons=False), channel_name="fake")
        assert result.metadata == {"locale": "en", METADATA_SYSTEM_LINKS_KEY: ("https://example.com/a", "https://example.com/b")}

    def test_a_downgrade_that_wrote_no_link_names_none(self) -> None:
        callback_only = ActionButton(label="OK", action_id="test:ok")
        msg = make_out(content="Choose:", components=((callback_only,),))
        result = downgrade_components(msg, ChannelCapabilities(buttons=False), channel_name="fake")
        assert result.metadata is None

    def test_select_menu_downgraded_independently(self) -> None:
        ch = FakeChannel(caps=ChannelCapabilities(buttons=True, select_menus=False))
        btn = ActionButton(label="OK", action_id="test:ok")
        sel = SelectMenu(
            action_id="test:sel",
            placeholder="Pick",
            options=(SelectOption(label="A", value="a"),),
        )
        msg = make_out(components=((btn,), (sel,)))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert len(result.components) == 1  # button row kept
        assert "A" in result.content or "Pick" in result.content

    def test_required_quick_replies_downgraded_when_unsupported(self) -> None:
        ch = FakeChannel(caps=ChannelCapabilities(quick_replies=False))
        qr = QuickReply(label="Yes", text="yes", required=True)
        msg = make_out(quick_replies=(qr,))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert len(result.quick_replies) == 0
        assert "Yes" in result.content

    def test_non_required_quick_replies_dropped_when_unsupported(self) -> None:
        ch = FakeChannel(caps=ChannelCapabilities(quick_replies=False))
        qr = QuickReply(label="Search", text="search")
        msg = make_out(quick_replies=(qr,))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert len(result.quick_replies) == 0
        assert "Search" not in result.content

    def test_mixed_quick_replies_only_required_downgraded(self) -> None:
        ch = FakeChannel(caps=ChannelCapabilities(quick_replies=False))
        suggestion = QuickReply(label="Search", text="search")
        action = QuickReply(label="Approve", text="/approve", required=True)
        msg = make_out(quick_replies=(suggestion, action))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert len(result.quick_replies) == 0
        assert "Approve" in result.content
        assert "Search" not in result.content

    def test_fallback_uses_english_by_default(self) -> None:
        """Test that fallback defaults to English for framework compliance."""
        ch = FakeChannel(caps=ChannelCapabilities(quick_replies=False))
        qr = QuickReply(label="Yes", text="yes", required=True)
        msg = make_out(quick_replies=(qr,))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert "Reply with a number" in result.content

    def test_fallback_uses_chinese_when_specified(self) -> None:
        """Test that fallback uses Chinese when explicitly requested."""
        ch = FakeChannel(caps=ChannelCapabilities(quick_replies=False))
        qr = QuickReply(label="Yes", text="yes", required=True)
        msg = OutboundMessage(
            channel="fake",
            recipient_id="user1",
            content="Do you agree?",
            user_id="test_user",
            quick_replies=(qr,),
            metadata={"locale": "zh"},
        )
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert "回复数字选择" in result.content
        assert "Reply with a number" not in result.content

    def test_downgrade_logs_info_message(self, caplog: pytest.LogCaptureFixture) -> None:
        """Test that downgrade events are logged at INFO level."""
        import logging

        caplog.set_level(logging.INFO)
        ch = FakeChannel(caps=ChannelCapabilities(buttons=False, quick_replies=False))
        button = ActionButton(label="Approve", action_id="approve")
        qr = QuickReply(label="Yes", text="yes", required=True)
        msg = OutboundMessage(
            channel="fake",
            recipient_id="user1",
            content="Choose:",
            user_id="test_user",
            components=((button,),),
            quick_replies=(qr,),
        )

        downgrade_components(msg, ch.capabilities, channel_name=ch.name)

        # Verify log was emitted
        assert len(caplog.records) == 1
        log_record = caplog.records[0]
        assert log_record.levelname == "INFO"
        assert "Downgrading components/media for channel 'fake'" in log_record.message
        assert "buttons" in log_record.message
        assert "quick_replies(1)" in log_record.message

    def test_url_button_downgrade_shows_link(self) -> None:
        """Test that URL buttons show the URL in fallback text."""
        ch = FakeChannel(caps=ChannelCapabilities(buttons=False))
        url_button = ActionButton(label="View Details", action_id="view", url="https://example.com/details")
        msg = make_out(components=((url_button,),))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert "View Details → https://example.com/details" in result.content
        assert "/view" not in result.content  # Should NOT show action_id for URL buttons

    def test_select_menu_without_placeholder_uses_default(self) -> None:
        """Test that SelectMenu without placeholder uses localized default text."""
        ch = FakeChannel(caps=ChannelCapabilities(select_menus=False))
        menu = SelectMenu(
            action_id="test:sel",
            placeholder="",  # Empty placeholder
            options=(
                SelectOption(label="Option A", value="a"),
                SelectOption(label="Option B", value="b"),
            ),
        )

        # English default
        msg_en = make_out(components=((menu,),))
        result_en = downgrade_components(msg_en, ch.capabilities, channel_name=ch.name)
        assert "Options:" in result_en.content or "• Options:" in result_en.content

        # Chinese
        msg_zh = OutboundMessage(
            channel="fake",
            recipient_id="user1",
            content="选择:",
            user_id="test_user",
            components=((menu,),),
            metadata={"locale": "zh"},
        )
        result_zh = downgrade_components(msg_zh, ch.capabilities, channel_name=ch.name)
        assert "选项:" in result_zh.content or "• 选项:" in result_zh.content

    def test_media_downgraded_when_unsupported(self) -> None:
        ch = FakeChannel(caps=ChannelCapabilities(media=False))
        media1 = MediaAttachment(media_type=MediaType.IMAGE, url="https://example.com/img.png")
        media2 = MediaAttachment(media_type=MediaType.VIDEO, path="/local/video.mp4")
        msg = make_out(content="Look at this:")
        msg = dataclasses.replace(msg, media=(media1, media2))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert len(result.media) == 0
        assert "[Image: https://example.com/img.png]" in result.content
        assert "Attachment not sent: video.mp4 (not supported in this chat)" in result.content

    def test_media_kept_when_supported(self) -> None:
        ch = FakeChannel(caps=ChannelCapabilities(media=True))
        media1 = MediaAttachment(media_type=MediaType.IMAGE, url="https://example.com/img.png")
        msg = make_out(content="Look at this:")
        msg = dataclasses.replace(msg, media=(media1,))
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert len(result.media) == 1
        assert "[Image: https://example.com/img.png]" not in result.content

    def test_mixed_components_and_media_downgraded_correctly(self) -> None:
        # Channel supports buttons but NOT media
        ch = FakeChannel(caps=ChannelCapabilities(buttons=True, media=False))
        btn = ActionButton(label="OK", action_id="test:ok")
        media1 = MediaAttachment(media_type=MediaType.IMAGE, url="https://example.com/img.png")

        msg = make_out(content="Choose:", components=((btn,),))
        msg = dataclasses.replace(msg, media=(media1,))

        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)

        # Buttons should be kept
        assert len(result.components) == 1
        kept = result.components[0][0]
        assert isinstance(kept, ActionButton)
        assert kept.label == "OK"

        # Media should be stripped and appended to text
        assert len(result.media) == 0
        assert "[Image: https://example.com/img.png]" in result.content

    def test_empty_media_list_ignored(self) -> None:
        ch = FakeChannel(caps=ChannelCapabilities(media=False))
        msg = make_out(content="Hello")
        msg = dataclasses.replace(msg, media=())
        result = downgrade_components(msg, ch.capabilities, channel_name=ch.name)
        assert result is msg
        assert result.content == "Hello"

    def test_each_lacking_capability_is_named_once_in_the_log(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.INFO)
        link = ActionButton(label="Open", action_id="artifact:open", url="https://example.com/a")
        other = ActionButton(label="Docs", action_id="docs:open", url="https://example.com/b")
        menu = SelectMenu(action_id="test:sel", placeholder="Pick", options=(SelectOption(label="A", value="a"),))
        msg = make_out(components=((link,), (other,), (menu, link)))
        downgrade_components(msg, ChannelCapabilities(), channel_name="fake")
        assert [r.message for r in caplog.records] == [
            "Downgrading components/media for channel 'fake': buttons, select_menus → text fallback"
        ]


class TestSpokenRoute:
    """A route that reads its text aloud writes no link: a URL spoken character by character is noise."""

    spoken = ChannelCapabilities(spoken=True)

    def test_a_link_button_writes_nothing_and_leaves_no_row(self) -> None:
        link = ActionButton(label="Continue in browser", action_id="web:continue_chat", url="https://example.com/chat-1")
        msg = make_out(content="Done.", components=((link,),))
        result = downgrade_components(msg, self.spoken, channel_name="voice")
        assert result.content == "Done."
        assert result.components == ()
        assert result.metadata is None

    def test_a_link_beside_a_select_menu_is_left_out_of_the_options_line(self) -> None:
        link = ActionButton(label="Open", action_id="artifact:open", url="https://example.com/a")
        menu = SelectMenu(action_id="test:sel", placeholder="Pick", options=(SelectOption(label="A", value="a"),))
        msg = make_out(content="Choose:", components=((menu, link),))
        result = downgrade_components(msg, self.spoken, channel_name="voice")
        assert result.content == "Choose:\n\n• Pick: A"
        assert result.metadata is None

    def test_what_a_caller_can_say_back_is_still_written(self) -> None:
        msg = make_out(content="Proceed?", quick_replies=(QuickReply(label="Yes", text="yes", required=True),))
        result = downgrade_components(msg, self.spoken, channel_name="voice")
        assert "1 Yes" in result.content
        assert "Reply with a number" in result.content

    def test_media_with_a_url_becomes_a_note_named_by_its_type_not_its_url(self) -> None:
        image = MediaAttachment(media_type=MediaType.IMAGE, url="https://cdn.example.com/chart.png")
        msg = dataclasses.replace(make_out(content="Here:"), media=(image,))
        result = downgrade_components(msg, self.spoken, channel_name="voice")
        assert result.media == ()
        assert result.content == "Here:\n\nAttachment not sent: image (not supported in this chat)"

    def test_media_with_a_file_name_keeps_that_name_in_the_note(self) -> None:
        image = MediaAttachment(media_type=MediaType.IMAGE, url="https://cdn.example.com/x", filename="chart.png")
        msg = dataclasses.replace(make_out(content="Here:"), media=(image,))
        result = downgrade_components(msg, self.spoken, channel_name="voice")
        assert result.content == "Here:\n\nAttachment not sent: chart.png (not supported in this chat)"

    def test_a_route_that_is_not_spoken_writes_the_same_link(self) -> None:
        link = ActionButton(label="Continue in browser", action_id="web:continue_chat", url="https://example.com/chat-1")
        msg = make_out(content="Done.", components=((link,),))
        result = downgrade_components(msg, ChannelCapabilities(spoken=False), channel_name="fake")
        assert result.content == "Done.\n\n• Continue in browser → https://example.com/chat-1"
        assert result.metadata == {METADATA_SYSTEM_LINKS_KEY: ("https://example.com/chat-1",)}
