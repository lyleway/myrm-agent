"""The filled-secret registry keeps each value with the browser context it was written in, and lets it go with that context."""

from __future__ import annotations

import gc
import weakref
from unittest.mock import MagicMock

from myrm_agent_harness.core.security.filled_secrets import FilledSecrets, get_filled_secrets


def test_a_value_is_known_only_to_the_context_it_was_written_in():
    registry = FilledSecrets()
    written_in, other = MagicMock(), MagicMock()

    registry.remember(written_in, "hunter2")
    registry.remember(written_in, "123456")

    assert registry.values_in(written_in) == frozenset({"hunter2", "123456"})
    assert registry.values_in(other) == frozenset()


def test_a_context_that_is_gone_takes_its_values_with_it():
    class _Context:
        pass

    registry = FilledSecrets()
    context = _Context()
    registry.remember(context, "hunter2")
    context_ref = weakref.ref(context)

    del context
    gc.collect()

    assert context_ref() is None


def test_the_process_wide_registry_is_one_instance():
    assert get_filled_secrets() is get_filled_secrets()
