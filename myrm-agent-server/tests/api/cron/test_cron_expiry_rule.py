"""The cron REST API refuses an expiry that has already passed or comes before the first run, on create and on edit.

[INPUT] The jobs router over a real CronManager and an in-memory store (the scheduler is never started).
[OUTPUT] Create and update answer 400 naming ``expires_at`` for a passed expiry and store nothing; a future expiry, no
expiry and clearing the expiry pass; a stored job whose expiry has passed stays editable through its other fields, also
by a form that sends the stored expiry back, and takes only a future expiry or none for the expiry itself. An expiry that is
not later than the first run answers 400 naming the first run, on create and for an edit that sets a new schedule, and an
edit that moves only the expiry is judged against now.
[POS] tests/api/cron/test_cron_expiry_rule.py
"""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from myrm_agent_harness.toolkits.cron import CronConfig, CronManager, CronScheduler
from myrm_agent_harness.toolkits.cron.stores import InMemoryCronStore

from app.api.cron.routes import helpers, jobs_router

_PASSED = datetime(2020, 1, 1, tzinfo=UTC)
_EVERY_HOUR = {"kind": "interval", "interval_ms": 3_600_000}


class _NoDelivery:
    async def deliver(self, job: object, result: object) -> None:
        pass


@dataclass
class Api:
    client: TestClient
    store: InMemoryCronStore

    def create(self, **fields: object) -> dict[str, object]:
        response = self.client.post(
            "/cron", json={"name": "job", "job_type": "agent", "prompt": "check", "schedule": _EVERY_HOUR, **fields}
        )
        assert response.status_code == 201, response.text
        body: dict[str, object] = response.json()
        return body

    def get(self, job_id: object) -> dict[str, object]:
        body: dict[str, object] = self.client.get(f"/cron/{job_id}").json()
        return body

    def let_expiry_pass(self, job_id: object) -> None:
        """Put the stored job into a state the API refuses to create: an expiry that has passed."""

        async def apply() -> None:
            job = await self.store.get_job(str(job_id))
            assert job is not None
            await self.store.save_job(replace(job, expires_at=_PASSED))

        asyncio.run(apply())

    def stored_count(self) -> int:
        return len(asyncio.run(self.store.list_jobs()))


@pytest.fixture
def api() -> Generator[Api, None, None]:
    store = InMemoryCronStore()
    scheduler = CronScheduler(store=store, runners={}, delivery=_NoDelivery(), config=CronConfig())
    manager = CronManager(store, scheduler, shell_enabled=True)
    app = FastAPI()
    app.include_router(jobs_router, prefix="/cron")
    with patch.object(helpers, "_get_manager", return_value=manager):
        yield Api(TestClient(app), store)


def _ahead(**delta: float) -> str:
    return (datetime.now(UTC) + timedelta(**delta)).isoformat()


def test_a_passed_expiry_is_refused_on_create_and_nothing_is_stored(api: Api) -> None:
    response = api.client.post(
        "/cron",
        json={
            "name": "job",
            "job_type": "agent",
            "prompt": "check",
            "schedule": _EVERY_HOUR,
            "expires_at": _PASSED.isoformat(),
        },
    )

    assert response.status_code == 400
    assert "expires_at" in response.json()["detail"]
    assert api.stored_count() == 0


@pytest.mark.parametrize("fields", [{}, {"expires_at": None}, {"expires_at": _ahead(days=1)}], ids=["absent", "null", "ahead"])
def test_a_job_is_created_without_an_expiry_or_with_a_future_one(api: Api, fields: dict[str, object]) -> None:
    created = api.create(**fields)

    assert (created["expires_at"] is None) == (fields.get("expires_at") is None)


def test_an_edit_to_a_passed_expiry_is_refused_and_leaves_the_job_as_it_was(api: Api) -> None:
    job_id = api.create(expires_at=_ahead(days=3))["id"]
    before = api.get(job_id)

    response = api.client.patch(f"/cron/{job_id}", json={"name": "renamed", "expires_at": _PASSED.isoformat()})

    assert response.status_code == 400
    assert "expires_at" in response.json()["detail"]
    assert api.get(job_id) == before


def test_an_edit_sets_a_future_expiry_or_clears_it(api: Api) -> None:
    job_id = api.create(expires_at=_ahead(days=3))["id"]

    assert api.client.patch(f"/cron/{job_id}", json={"expires_at": _ahead(days=30)}).status_code == 200
    assert api.client.patch(f"/cron/{job_id}", json={"expires_at": None}).json()["expires_at"] is None


def test_an_expiry_before_the_first_run_is_refused_on_create_and_nothing_is_stored(api: Api) -> None:
    response = api.client.post(
        "/cron",
        json={
            "name": "job",
            "job_type": "agent",
            "prompt": "check",
            "schedule": _EVERY_HOUR,
            "expires_at": _ahead(minutes=30),
        },
    )

    assert response.status_code == 400
    assert "expires_at" in response.json()["detail"] and "first run" in response.json()["detail"]
    assert api.stored_count() == 0


def test_a_new_schedule_that_first_runs_after_the_expiry_is_refused_and_leaves_the_job_as_it_was(api: Api) -> None:
    job_id = api.create(expires_at=_ahead(days=1))["id"]
    before = api.get(job_id)

    response = api.client.patch(f"/cron/{job_id}", json={"schedule": {"kind": "interval", "interval_ms": 3 * 24 * 3_600_000}})

    assert response.status_code == 400
    assert "first run" in response.json()["detail"]
    assert api.get(job_id) == before


def test_an_edit_that_moves_only_the_expiry_is_judged_against_now_not_the_next_run(api: Api) -> None:
    job_id = api.create()["id"]

    response = api.client.patch(f"/cron/{job_id}", json={"expires_at": _ahead(minutes=30)})

    assert response.status_code == 200


class TestAStoredJobWhoseExpiryHasPassed:
    @pytest.fixture
    def job_id(self, api: Api) -> object:
        job_id = api.create(expires_at=_ahead(days=3))["id"]
        api.let_expiry_pass(job_id)
        return job_id

    def test_is_editable_through_every_other_field(self, api: Api, job_id: object) -> None:
        response = api.client.patch(f"/cron/{job_id}", json={"name": "renamed"})

        assert (response.status_code, response.json()["name"]) == (200, "renamed")

    def test_is_editable_by_a_form_that_sends_its_expiry_back_unchanged(self, api: Api, job_id: object) -> None:
        stored_expiry = api.get(job_id)["expires_at"]

        response = api.client.patch(f"/cron/{job_id}", json={"name": "renamed", "expires_at": stored_expiry})

        assert (response.status_code, response.json()["name"]) == (200, "renamed")

    def test_refuses_another_passed_expiry(self, api: Api, job_id: object) -> None:
        response = api.client.patch(f"/cron/{job_id}", json={"expires_at": (_PASSED + timedelta(days=1)).isoformat()})

        assert response.status_code == 400
        assert "expires_at" in response.json()["detail"]

    def test_takes_a_future_expiry_or_none(self, api: Api, job_id: object) -> None:
        assert api.client.patch(f"/cron/{job_id}", json={"expires_at": _ahead(days=30)}).status_code == 200
        assert api.client.patch(f"/cron/{job_id}", json={"expires_at": None}).json()["expires_at"] is None
