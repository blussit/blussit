"""S1.2 — `MoneyService.commit(intent)`: every money intent is ONE transaction; obligations ride inside it, soft side effects
run after it, and the Finance cache is dropped for an intent that moves revenue."""
import pytest
from bson import ObjectId

from app.services import booking_money as bm
from app.services import finance_service
from app.services.money_service import INTENTS, REVENUE_INTENTS, MoneyService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_captain_due_refresh import _complete


async def _booking(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    s["admin"] = await h.admin(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    return s, b["id"]


def test_the_intent_list_is_pinned():
    assert INTENTS == {
        "apply_payment", "cancel", "price_change", "settle_captain_wallet",
        "record_tip", "logged_discount", "logged_job", "restore",
    }
    assert REVENUE_INTENTS < INTENTS and "settle_captain_wallet" not in REVENUE_INTENTS


@pytest.mark.asyncio
async def test_an_unknown_intent_is_refused(db):
    with pytest.raises(ValueError):
        await MoneyService(db).commit("make_money_up", lambda s: None)


@pytest.mark.asyncio
async def test_a_failing_intent_leaves_nothing_behind_and_runs_no_post(db):
    _s, bid = await _booking(db)
    posted = []

    async def body(session):
        await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"amount_paid": 123.0}}, session=session)
        raise RuntimeError("boom")

    async def post(result):
        posted.append(result)

    with pytest.raises(RuntimeError):
        await MoneyService(db).commit("apply_payment", body, post=post)
    assert (await db.bookings.find_one({"_id": ObjectId(bid)})).get("amount_paid") != 123.0
    assert posted == []


@pytest.mark.asyncio
async def test_post_runs_after_the_commit_and_never_inside_a_callers_transaction(db):
    _s, bid = await _booking(db)
    seen = []

    async def body(session):
        await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"amount_paid": 77.0}}, session=session)
        return {"ok": 1}

    async def post(result):
        # committed by now: a plain read outside any transaction sees it
        seen.append((await db.bookings.find_one({"_id": ObjectId(bid)})).get("amount_paid"))

    assert await MoneyService(db).commit("apply_payment", body, post=post) == {"ok": 1}
    assert seen == [77.0]

    async def outer(session):
        await MoneyService(db).commit("apply_payment", body, session=session, post=post)

    async with await db.client.start_session() as own:
        await own.with_transaction(outer)
    assert seen == [77.0], "a post hook must not run inside a caller's still-open transaction"


@pytest.mark.asyncio
async def test_the_captain_wallet_settles_inside_the_same_transaction(db):
    s, bid = await _booking(db)
    await _complete(db, s, bid)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"captain_wallet_posted": 0.0}})
    before = await db.bookings.find_one({"_id": ObjectId(bid)})
    target = bm.captain_wallet_target(before)

    async def body(session):
        return {"ids": [bid]}

    await MoneyService(db).commit("apply_payment", body, settle_booking_ids=lambda r: r["ids"])
    after = await db.bookings.find_one({"_id": ObjectId(bid)})
    assert bm.captain_wallet_posted(after) == pytest.approx(target)

    # …and a failure after the settle rolls the wallet back with it
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"captain_wallet_posted": 0.0}})
    rows_before = await db.wallet_transactions.count_documents({"booking_id": bid})

    async def failing(session):
        raise RuntimeError("after")

    with pytest.raises(RuntimeError):
        await MoneyService(db).commit("apply_payment", failing, settle_booking_ids=[bid])
    assert await db.wallet_transactions.count_documents({"booking_id": bid}) == rows_before


@pytest.mark.asyncio
async def test_only_revenue_intents_drop_the_finance_cache(db, monkeypatch):
    drops = []
    monkeypatch.setattr(finance_service, "clear_cache", lambda: drops.append(1))

    async def body(session):
        return None

    await MoneyService(db).commit("settle_captain_wallet", body)
    assert drops == []
    await MoneyService(db).commit("price_change", body)
    await MoneyService(db).commit("apply_payment", body)
    await MoneyService(db).commit("cancel", body)
    assert len(drops) == 3
