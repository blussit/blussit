"""SocietyMoney (money programme, wave 2, worker P — docs/MONEY_SINGLE_SOURCE.md §8): society plans on the single-writer pattern.

  * an activation / a renewal appends ONE keyed `society_payment` event inside the transaction that writes the passes and the
    `society_payments` revenue row; a crash at the event takes everything back and the same action can be repeated;
  * a cancel is ONE transaction (passes, enrollment, refund events); online-paid cars become a refund due (never a wallet credit);
  * marking cars washed is ONE transaction: the attendance row, one wash record per car carrying captain / center / visit ids,
    one keyed event per car, and the `on_wash_marked` hook (the captain-pay worker extends it); a repeat changes nothing, an
    un-mark is a correction with its own event and hook.

Local Mongo only."""
import inspect

import pytest
from bson import ObjectId

from app.schemas.society_schema import ArriveRequest
from app.services import money_events as me
from app.services.society_money import SocietyMoney
from app.services.society_service import SocietyService
from tests.test_acid_plans_payments import _Boom
from tests.test_money_agreement import _leave_no_adjustment_rows_behind, _leave_no_bookings_behind, _no_staff_throttle  # noqa: F401
from tests.test_money_events import ledger_on  # noqa: F401 — the switch fixture
from tests.test_society_audit_fixes import _active, _society, rig  # noqa: F401 — fixtures / helpers
from tests.society_factories import enroll, make_resident

pytestmark = pytest.mark.asyncio


async def _events(db, entity_id, entity_type="society_payment"):
    return await me.entity_events_of(db, entity_type, entity_id)


async def test_an_activation_appends_one_keyed_sale_event_with_the_center(db, cleanup, rig, ledger_on):
    resident, enrollment_id, sub_ids = await _active(db, cleanup, rig, cars=2)
    payment = await db.society_payments.find_one({"enrollment_id": enrollment_id})
    events = await _events(db, str(payment["_id"]))
    assert len(events) == 1 and events[0]["kind"] == "sale" and events[0]["key"] == f"society_payment:{payment['_id']}"
    assert events[0]["amount_paise"] == round(float(payment["amount"]) * 100) > 0
    assert events[0]["center_id"] == rig.center["id"] and events[0]["detail"]["car_count"] == 2
    assert sorted(events[0]["detail"]["subscription_ids"]) == sorted(sub_ids)
    assert await db.customer_wallet_ledger.count_documents({"customer_id": str(resident["_id"])}) == 0


async def test_a_crash_at_the_sale_event_leaves_no_passes_and_the_activation_can_be_repeated(db, cleanup, rig, monkeypatch, ledger_on):
    resident = await make_resident(db, cleanup)
    view = await enroll(db, rig.society, resident, rig.plan["id"], cars=1)
    service = SocietyService(db)
    enrollment = await service.get_enrollment(view["id"])
    status_before = enrollment["status"]

    async def boom(*a, **kw):
        raise _Boom("crash writing the event")

    monkeypatch.setattr(me, "record_entity_event", boom)
    with pytest.raises(_Boom):
        await SocietyService(db).activate(enrollment, method="cash", actor_id=rig.manager)
    assert await db.user_subscriptions.count_documents({"enrollment_id": view["id"]}) == 0
    assert await db.society_payments.count_documents({"enrollment_id": view["id"]}) == 0
    assert (await service.get_enrollment(view["id"]))["status"] == status_before
    monkeypatch.undo()
    done = await SocietyService(db).activate(await service.get_enrollment(view["id"]), method="cash", actor_id=rig.manager)
    assert done["activated"] == 1
    payment = await db.society_payments.find_one({"enrollment_id": view["id"]})
    assert len(await _events(db, str(payment["_id"]))) == 1


async def test_a_renewal_appends_its_own_event(db, cleanup, rig, ledger_on):
    resident, enrollment_id, sub_ids = await _active(db, cleanup, rig, cars=1)
    service = SocietyService(db)
    # the renewal window opens near the end of the month: bring the pass to it
    from datetime import timedelta

    from app.utils.timezone import now_ist

    await db.user_subscriptions.update_one({"_id": ObjectId(sub_ids[0])}, {"$set": {"end_date": now_ist() + timedelta(days=1)}})
    out = await service.renew(await service.get_enrollment(enrollment_id), method="cash", actor_id=rig.manager)
    assert out["renewed"] == 1
    renewal = await db.society_payments.find_one({"enrollment_id": enrollment_id, "kind": "renewal"})
    events = await _events(db, str(renewal["_id"]))
    assert len(events) == 1 and events[0]["kind"] == "renewal" and events[0]["amount_paise"] == round(float(renewal["amount"]) * 100)


async def test_cancel_is_one_transaction_and_an_online_car_becomes_a_refund_due_never_a_wallet_credit(db, cleanup, rig, ledger_on):
    resident, enrollment_id, sub_ids = await _active(db, cleanup, rig, cars=2)
    online, cash = sub_ids
    await db.user_subscriptions.update_one({"_id": ObjectId(online)}, {"$set": {"payment_method": "online", "amount_paid": 600.0}})
    service = SocietyService(db)
    enrollment = await service.get_enrollment(enrollment_id)
    await service.cancel(enrollment, vehicle_ids=None, actor_id=rig.manager, reason="moved out")
    for sid in sub_ids:
        assert (await db.user_subscriptions.find_one({"_id": ObjectId(sid)}))["status"] == "cancelled"
    ledger = await db.society_payments.find_one({"subscription_ids": online})
    events = await _events(db, str(ledger["_id"]))
    kinds = {e["detail"]["subscription_id"]: (e["kind"], e["amount_paise"]) for e in events if e["kind"] in ("refund_due", "cancel")}
    assert kinds[online] == ("refund_due", -60000) and kinds[cash] == ("cancel", 0)
    assert await db.customer_wallet_ledger.count_documents({"customer_id": str(resident["_id"])}) == 0
    # cancelling again is refused and records nothing new
    with pytest.raises(Exception):
        await service.cancel(await service.get_enrollment(enrollment_id), vehicle_ids=None, actor_id=rig.manager)
    assert len([e for e in await _events(db, str(ledger["_id"])) if e["kind"] in ("refund_due", "cancel")]) == 2


async def test_a_crash_at_the_refund_event_leaves_the_plans_active(db, cleanup, rig, monkeypatch, ledger_on):
    resident, enrollment_id, sub_ids = await _active(db, cleanup, rig, cars=1)
    service = SocietyService(db)
    real = me.record_entity_event

    async def boom_on_refund(db_, session, entity_type, entity_id, kind, *a, **kw):
        if kind in ("refund_due", "cancel"):
            raise _Boom("crash writing the refund event")
        return await real(db_, session, entity_type, entity_id, kind, *a, **kw)

    monkeypatch.setattr(me, "record_entity_event", boom_on_refund)
    with pytest.raises(_Boom):
        await service.cancel(await service.get_enrollment(enrollment_id), vehicle_ids=None, actor_id=rig.manager)
    monkeypatch.undo()
    assert (await db.user_subscriptions.find_one({"_id": ObjectId(sub_ids[0])}))["status"] == "active"  # not half-cancelled
    assert (await service.get_enrollment(enrollment_id))["status"] == "active"


async def _visit(db, cleanup, rig, cars=2):
    resident, enrollment_id, sub_ids = await _active(db, cleanup, rig, cars=cars)
    service = SocietyService(db)
    await service.set_captain(await _society(db, rig.sid), rig.captain, None)
    await service.arrive(rig.captain, rig.sid, ArriveRequest())
    subs = [await db.user_subscriptions.find_one({"_id": ObjectId(s)}) for s in sub_ids]
    return service, [s["vehicle_id"] for s in subs], sub_ids


async def test_marking_washed_is_one_transaction_with_a_wash_record_an_event_and_the_hook(db, cleanup, rig, monkeypatch, ledger_on):
    service, vehicles, sub_ids = await _visit(db, cleanup, rig)
    calls: list[dict] = []

    async def recorder(db_, session, wash):
        assert session is not None  # inside the transaction
        calls.append(dict(wash))

    monkeypatch.setattr(SocietyMoney, "on_wash_marked", staticmethod(recorder))
    await service.set_washed(rig.captain, rig.sid, [vehicles[0]])
    att = await db.society_attendance.find_one({"society_id": rig.sid})
    assert att["washed_vehicle_ids"] == [vehicles[0]]
    [wash] = att["washes"]
    assert wash["captain_id"] == rig.captain and wash["center_id"] == rig.center["id"] and wash["visit_id"] == str(att["_id"])
    assert wash["vehicle_id"] == vehicles[0] and wash["subscription_id"] == sub_ids[0] and wash["society_id"] == rig.sid
    assert len(calls) == 1 and calls[0]["visit_id"] == str(att["_id"]) and calls[0]["captain_id"] == rig.captain
    events = await _events(db, f"wash:{att['_id']}")
    assert len(events) == 1 and events[0]["kind"] == "wash" and events[0]["amount_paise"] == 0
    assert events[0]["captain_id"] == rig.captain and events[0]["center_id"] == rig.center["id"]

    # the same call again changes nothing (no second record, no second event, the hook is not called twice)
    await service.set_washed(rig.captain, rig.sid, [vehicles[0]])
    att = await db.society_attendance.find_one({"society_id": rig.sid})
    assert len(att["washes"]) == 1 and len(await _events(db, f"wash:{att['_id']}")) == 1 and len(calls) == 1


async def test_unmarking_a_car_is_a_correction_with_its_own_event_and_hook(db, cleanup, rig, monkeypatch, ledger_on):
    service, vehicles, _ = await _visit(db, cleanup, rig)
    removed: list[dict] = []

    async def recorder(db_, session, wash):
        removed.append(dict(wash))

    monkeypatch.setattr(SocietyMoney, "on_wash_unmarked", staticmethod(recorder))
    await service.set_washed(rig.captain, rig.sid, vehicles)
    await service.set_washed(rig.captain, rig.sid, [vehicles[0]])
    att = await db.society_attendance.find_one({"society_id": rig.sid})
    assert att["washed_vehicle_ids"] == [vehicles[0]] and [w["vehicle_id"] for w in att["washes"]] == [vehicles[0]]
    kinds = sorted(e["kind"] for e in await _events(db, f"wash:{att['_id']}"))
    assert kinds == ["wash", "wash", "wash_removed"]
    assert [w["vehicle_id"] for w in removed] == [vehicles[1]]


async def test_a_crash_in_the_hook_leaves_the_visit_exactly_as_it_was(db, cleanup, rig, monkeypatch, ledger_on):
    service, vehicles, _ = await _visit(db, cleanup, rig, cars=1)

    async def boom(db_, session, wash):
        raise _Boom("crash accruing the pay")

    monkeypatch.setattr(SocietyMoney, "on_wash_marked", staticmethod(boom))
    with pytest.raises(_Boom):
        await service.set_washed(rig.captain, rig.sid, vehicles)
    att = await db.society_attendance.find_one({"society_id": rig.sid})
    assert not att.get("washed_vehicle_ids") and not att.get("washes")
    assert await _events(db, f"wash:{att['_id']}") == []
    monkeypatch.undo()
    await service.set_washed(rig.captain, rig.sid, vehicles)
    assert (await db.society_attendance.find_one({"society_id": rig.sid}))["washed_vehicle_ids"] == vehicles


async def test_the_hook_contract_is_stable_for_the_captain_pay_side():
    for name in ("on_wash_marked", "on_wash_unmarked"):
        params = list(inspect.signature(getattr(SocietyMoney, name)).parameters)
        assert params == ["db", "session", "wash"], (name, params)
        assert inspect.iscoroutinefunction(getattr(SocietyMoney, name))
