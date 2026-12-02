"""Tests for the model-parameter compatibility helpers in ``utils/model_kwargs.py``."""

from myrm_agent_harness.toolkits.llms.utils.model_kwargs import clean_model_kwargs


def test_the_keys_it_is_told_to_drop_go_at_both_levels() -> None:
    kwargs = {"temperature": 0.7, "seed": 1, "model_kwargs": {"seed": 1, "top_k": 5}}

    assert clean_model_kwargs(kwargs, "gpt-4", ["seed"]) == {"temperature": 0.7, "model_kwargs": {"top_k": 5}}


def test_response_format_is_dropped_for_a_model_that_rejects_it() -> None:
    kwargs = {"temperature": 0.7, "response_format": {"type": "json_object"}}

    assert "response_format" not in clean_model_kwargs(kwargs, "qwen-plus")


def test_response_format_is_kept_for_a_model_that_takes_it() -> None:
    kwargs = {"temperature": 0.7, "response_format": {"type": "json_object"}}

    assert clean_model_kwargs(kwargs, "gpt-4o") == kwargs
