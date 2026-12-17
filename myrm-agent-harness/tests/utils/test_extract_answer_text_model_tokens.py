"""Tests for the ``keep_model_tokens`` option of ``extract_answer_text``."""

from myrm_agent_harness.utils.chat_utils import extract_answer_text


class _FakeResponse:
    def __init__(self, content: object, additional_kwargs: dict[str, object] | None = None) -> None:
        self.content = content
        if additional_kwargs is not None:
            self.additional_kwargs = additional_kwargs


def test_model_tokens_are_removed_by_default() -> None:
    """Leaked chat-template tokens never reach a user-facing answer."""
    response = _FakeResponse("<|im_start|>assistant\nanswer<|im_end|>")

    assert extract_answer_text(response) == "assistant\nanswer"


def test_keep_model_tokens_hands_the_leak_to_the_caller() -> None:
    """A caller that judges the leak itself needs the tokens, not the plain word they leave behind."""
    response = _FakeResponse("<think>plan</think><|im_start|>assistant\nanswer<|im_end|>")

    assert extract_answer_text(response, keep_model_tokens=True) == "<|im_start|>assistant\nanswer<|im_end|>"


def test_keep_model_tokens_applies_to_block_lists_and_the_reasoning_fallback() -> None:
    blocks = _FakeResponse([{"type": "text", "text": "<|channel|>final<|message|>answer"}])
    assert extract_answer_text(blocks, keep_model_tokens=True) == "<|channel|>final<|message|>answer"

    reasoning = _FakeResponse(None, {"reasoning_content": "<|im_end|>reasoned"})
    assert extract_answer_text(reasoning, keep_model_tokens=True) == "<|im_end|>reasoned"


def test_keep_model_tokens_still_removes_control_characters() -> None:
    response = _FakeResponse("a\x07<|im_end|>b\ufffd")

    assert extract_answer_text(response, keep_model_tokens=True) == "a<|im_end|>b"
