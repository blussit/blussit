"""Idempotent POSTs: a retried / double-clicked request returns the first result, once."""
import asyncio

import pytest

from app.core.exceptions import AppException, ConflictException, ValidationException
from app.core.idempotency import run_idempotent


async def _run(db, fn, *, key=None, scope="u1", route="r", body=None):
    return await run_idempotent(db, header_key=key, scope=scope, route=route, body=body if body is not None else {"a": 1}, fn=fn)


@pytest.mark.asyncio
async def test_same_request_runs_once_and_replays(db):
    await db.idempotency_keys.delete_many({})
    calls = {"n": 0}

    async def make():
        calls["n"] += 1
        return {"success": True, "data": {"order": calls["n"]}}

    first = await _run(db, make, key="key-12345678")
    second = await _run(db, make, key="key-12345678")
    assert calls["n"] == 1
    assert first == {"success": True, "data": {"order": 1}}
    assert second.status_code == 200 and second.headers["idempotent-replay"] == "true"
    assert b'"order":1' in second.body


@pytest.mark.asyncio
async def test_implicit_double_submit_is_collapsed_without_a_header(db, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "IDEMPOTENCY_IMPLICIT_SECONDS", 8, raising=False)
    await db.idempotency_keys.delete_many({})
    calls = {"n": 0}

    async def make():
        calls["n"] += 1
        return {"ok": calls["n"]}

    await _run(db, make, body={"cart": [1, 2]})
    await _run(db, make, body={"cart": [1, 2]})
    assert calls["n"] == 1
    await _run(db, make, body={"cart": [1, 2, 3]})  # a different request is NOT collapsed
    assert calls["n"] == 2
    await _run(db, make, body={"cart": [1, 2]}, scope="someone-else")  # nor is another user's
    assert calls["n"] == 3


@pytest.mark.asyncio
async def test_failed_first_attempt_is_forgotten_so_the_retry_runs(db):
    await db.idempotency_keys.delete_many({})
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise AppException("slot just taken")
        return {"ok": True}

    with pytest.raises(AppException):
        await _run(db, flaky, key="key-abcdefgh")
    assert await _run(db, flaky, key="key-abcdefgh") == {"ok": True}
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_key_reused_with_a_different_body_is_refused(db):
    await db.idempotency_keys.delete_many({})

    async def make():
        return {"ok": 1}

    await _run(db, make, key="key-reuse-1234", body={"a": 1})
    with pytest.raises(ValidationException):
        await _run(db, make, key="key-reuse-1234", body={"a": 2})


@pytest.mark.asyncio
async def test_concurrent_duplicate_is_told_to_wait_not_run_twice(db):
    await db.idempotency_keys.delete_many({})
    calls = {"n": 0}
    gate = asyncio.Event()

    async def slow():
        calls["n"] += 1
        await gate.wait()
        return {"ok": 1}

    first = asyncio.create_task(_run(db, slow, key="key-concurrent-1"))
    await asyncio.sleep(0.2)
    with pytest.raises(ConflictException):
        await _run(db, slow, key="key-concurrent-1")
    gate.set()
    assert await first == {"ok": 1}
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_bad_key_shape_is_rejected(db):
    async def make():
        return {}

    with pytest.raises(ValidationException):
        await _run(db, make, key="short")


@pytest.mark.asyncio
async def test_implicit_mode_can_be_switched_off(db, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "IDEMPOTENCY_IMPLICIT_SECONDS", 0, raising=False)
    calls = {"n": 0}

    async def make():
        calls["n"] += 1
        return {"ok": calls["n"]}

    await _run(db, make)
    await _run(db, make)
    assert calls["n"] == 2  # identical bodies run twice when the guard is off
