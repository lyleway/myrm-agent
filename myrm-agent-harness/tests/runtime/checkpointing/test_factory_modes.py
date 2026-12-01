"""Checkpointer factory mode validation and fail-fast behavior."""

import logging
from pathlib import Path

import pytest

from myrm_agent_harness.runtime.checkpointing.factory import create_checkpointer


@pytest.mark.asyncio
async def test_unsupported_checkpointer_mode_raises() -> None:
    with pytest.raises(ValueError, match="Unsupported checkpointer mode"):
        await create_checkpointer(mode="postgres")


@pytest.mark.asyncio
async def test_memory_mode_returns_memory_saver() -> None:
    saver, cleanup = await create_checkpointer(mode="memory")
    from langgraph.checkpoint.memory import MemorySaver

    assert isinstance(saver, MemorySaver)
    await cleanup()


@pytest.mark.asyncio
async def test_sqlite_mode_succeeds_on_temp_path(tmp_path: Path) -> None:
    db_path = tmp_path / "checkpoints" / "test.db"
    saver, cleanup = await create_checkpointer(mode="sqlite", sqlite_db_path=str(db_path))
    try:
        assert saver is not None
        assert db_path.is_file()
    finally:
        await cleanup()


@pytest.mark.asyncio
async def test_sqlite_mode_raises_when_path_not_writable(tmp_path: Path) -> None:
    db_file = tmp_path / "readonly.db"
    db_file.write_text("block", encoding="utf-8")
    db_file.chmod(0o444)

    with pytest.raises(RuntimeError, match="Failed to initialize SQLite checkpointer"):
        await create_checkpointer(mode="sqlite", sqlite_db_path=str(db_file))


@pytest.mark.asyncio
async def test_sqlite_mode_raises_when_sqlite_package_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "langgraph.checkpoint.sqlite", None)
    monkeypatch.setitem(sys.modules, "langgraph.checkpoint.sqlite.aio", None)

    with pytest.raises(ImportError, match="langgraph-checkpoint-sqlite"):
        await create_checkpointer(mode="sqlite", sqlite_db_path=":memory:")


class TestPickleSerde:
    """Round-trip coverage for the checkpoint serializer used by every SQLite saver."""

    def test_round_trip_preserves_payload(self) -> None:
        from myrm_agent_harness.runtime.checkpointing.factory import PickleSerde

        serde = PickleSerde()
        payload = {"messages": ["a", "b"], "nested": {"n": 1}}

        kind, blob = serde.dumps_typed(payload)

        assert kind == "dill"
        assert serde.loads_typed((kind, blob)) == payload

    def test_dill_failure_falls_back_to_pickle(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import dill

        from myrm_agent_harness.runtime.checkpointing.factory import PickleSerde

        def boom(obj: object) -> bytes:
            raise TypeError("dill cannot handle this")

        monkeypatch.setattr(dill, "dumps", boom)
        serde = PickleSerde()

        kind, blob = serde.dumps_typed({"k": "v"})

        assert kind == "pickle"
        assert serde.loads_typed((kind, blob)) == {"k": "v"}

    def test_large_payload_is_still_serialized(self) -> None:
        from myrm_agent_harness.runtime.checkpointing.factory import PickleSerde

        serde = PickleSerde()
        big = {"blob": "x" * 200_000}

        kind, blob = serde.dumps_typed(big)

        assert len(blob) > 100_000
        assert serde.loads_typed((kind, blob)) == big

    def test_large_payload_size_is_debug_noise_not_a_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        from myrm_agent_harness.runtime.checkpointing.factory import PickleSerde

        with caplog.at_level(logging.DEBUG, logger="myrm_agent_harness.runtime.checkpointing.factory"):
            PickleSerde().dumps_typed({"blob": "x" * 200_000})

        large = [record for record in caplog.records if "Large checkpoint detected" in record.getMessage()]
        assert [record.levelno for record in large] == [logging.DEBUG]

    def test_unknown_serialization_kind_is_rejected(self) -> None:
        from myrm_agent_harness.runtime.checkpointing.factory import PickleSerde

        with pytest.raises(ValueError, match="Unsupported serialization type"):
            PickleSerde().loads_typed(("msgpack", b""))
