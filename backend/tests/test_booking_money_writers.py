"""W6 (docs/MONEY_SINGLE_SOURCE.md S1.3 / S1.4 / §6.5): the booking-side money writers go through ONE writer.

  - the tip: one pure bucket rule (`booking_money.move_tip_buckets`) and one intent (`MoneyService.record_tip`)
  - the logged job: discount + tip + commission + franchise share commit in ONE transaction (audit A1)
  - the pass wash goes back to the pass INSIDE the cancel / delete transaction (audit A10)
  - the refund-due flip and the pay re-sync it causes are ONE transaction, never swallowed (audit A2)
  - the restored bill (recycle bin) is computed in booking_money and written with a `money_rev` bump
"""
import itertools

import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.schemas.booking_schema import QuickBookingLine
from app.services import booking_money as bm
from app.services import money_invariants as mi
from app.services.booking_service import BookingService
from app.services.money_service import MoneyService
from app.services.payment_service import PaymentService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.conftest import cleanup, db  # noqa: F401 — fixtures
from tests.factories import get_hatchback_type_id, get_star_wash_service_id, make_manager, make_service_center
from tests.test_manager_done_jobs import _log, _track

pytestmark = pytest.mark.asyncio

_PHONES = itertools.count(1)


# -- the tip: old rule vs the shared rule -----------------------------------------------------------------------------


def _old_record_tip_buckets(car: dict, old: float, target: float, tip_method: str) -> tuple[float, float]:
    """The bucket arithmetic exactly as `BookingService._record_tip` used to spell it out (copied before the move)."""
    method = car.get("tip_method")
    if method is None:
        method = "cash" if car.get("payment_method") == "cash" else "online"
    current = "paid_online" if method == "online" else "paid_cash"
    received_before = bm.amount_paid_of(car)
    cash, online = bm.received_by_method(car)
    if car.get("paid_cash") is None and car.get("paid_online") is None:
        cash, online = (received_before, 0.0) if car.get("payment_method") == "cash" else (0.0, received_before)
    buckets = {"paid_cash": cash, "paid_online": online}
    buckets[current] = round(buckets[current] - old, 2)
    buckets["paid_online" if tip_method == "online" else "paid_cash"] += target
    return max(0.0, round(buckets["paid_cash"], 2)), max(0.0, round(buckets["paid_online"], 2))


def _old_admin_edit_buckets(lead: dict, old_tip: float, tip_new: float, method: str) -> tuple[float, float]:
    """…and as `BookingAdminEditService._money` spelled it (its own copy)."""
    cash, online = bm.received_by_method(lead)
    old_bucket = "paid_online" if (lead.get("tip_method") == "online") else "paid_cash"
    if lead.get("tip_method") is None:
        old_bucket = "paid_cash" if lead.get("payment_method") == "cash" else "paid_online"
    buckets = {"paid_cash": cash, "paid_online": online}
    buckets[old_bucket] = round(buckets[old_bucket] - old_tip, 2)
    buckets["paid_online" if method == "online" else "paid_cash"] = round(
        buckets["paid_online" if method == "online" else "paid_cash"] + tip_new, 2)
    return buckets["paid_cash"], buckets["paid_online"]


def _tip_shapes():
    for pm, tip_method, shape in itertools.product(("cash", "online"), (None, "cash", "online"), ("modern", "legacy_paid", "legacy_pending")):
        car = {"payment_method": pm, "tip_method": tip_method, "total_amount": 530.0, "payment_status": "paid", "status": "completed"}
        old = 30.0 if tip_method else 0.0
        if shape == "modern":
            car.update({"amount_paid": 530.0, "paid_cash": 500.0 if pm == "cash" else 0.0, "paid_online": 0.0 if pm == "cash" else 500.0})
            # the tip sits in ITS bucket: move that 30 there
            car["paid_online" if tip_method == "online" else "paid_cash"] = round(car["paid_online" if tip_method == "online" else "paid_cash"] + 0.0, 2)
            car["paid_cash"], car["paid_online"] = (530.0, 0.0) if pm == "cash" and tip_method != "online" else car["paid_cash"], car["paid_online"]
        elif shape == "legacy_paid":
            car["tip_amount"] = old
        else:
            car.update({"payment_status": "pending", "amount_paid": None})
        car.setdefault("tip_amount", old)
        yield car, old


@pytest.mark.parametrize("new_tip,new_method", [(0.0, None), (30.0, "cash"), (50.0, "online"), (30.0, "online")])
def test_the_shared_tip_bucket_rule_equals_both_old_copies(new_tip, new_method):
    for car, old in _tip_shapes():
        shared = bm.move_tip_buckets(car, old, new_tip, new_method)
        # the tip intent clamps and rounds what it stores — exactly the old `_record_tip` result
        stored = (max(0.0, round(shared[0], 2)), max(0.0, round(shared[1], 2)))
        assert stored == _old_record_tip_buckets(car, old, new_tip, new_method or "cash"), (car, old, new_tip, new_method)
        # the admin edit keeps its own negative check, so it reads the unclamped pair — same as its old copy where it
        # applied (a booking whose received money sits in the per-method fields, or a legacy PAID one)
        if car.get("paid_cash") is not None or car.get("payment_status") == "paid":
            assert shared == _old_admin_edit_buckets(car, old, new_tip, new_method or "cash"), (car, old, new_tip, new_method)


def test_the_current_bucket_of_a_tip_with_no_method_follows_the_payment_method():
    assert bm.tip_current_bucket({"tip_method": None, "payment_method": "cash"}) == "paid_cash"
    assert bm.tip_current_bucket({"tip_method": None, "payment_method": "online"}) == "paid_online"
    assert bm.tip_current_bucket({"tip_method": "online", "payment_method": "cash"}) == "paid_online"
    assert BookingService._tip_bucket({"tip_method": "cash", "payment_method": "online"}) == "paid_cash"


# -- the logged job -----------------------------------------------------------------------------------------------------


async def _logged_rig(db, cleanup):
    center = await make_service_center(db, pincode="452066")
    cleanup.append(("service_centers", {"_id": ObjectId(center)}))
    mgr = await make_manager(db, center)
    rig = {"hatchback": await get_hatchback_type_id(db), "star": await get_star_wash_service_id(db)}
    phone = f"9666{next(_PHONES):06d}"
    _track(cleanup, phone)
    return center, mgr, rig, phone


def _lines(rig):
    return [QuickBookingLine(vehicle_type=rig["hatchback"], quantity=1, service_ids=[rig["star"]])]


async def test_a_logged_job_with_discount_and_tip_is_one_consistent_money_write(db, cleanup):
    center, mgr, rig, phone = await _logged_rig(db, cleanup)
    res = await BookingService(db).create_manager_logged_visit(
        _log(rig, phone, discount_amount=50, tip_amount=30, lines=_lines(rig)), manager_id=mgr, manager_center_id=center,
    )
    d = await db.bookings.find_one({"_id": ObjectId(res["bookings"][0]["id"])})
    assert d["manager_discount"] == 50 and d["tip_amount"] == 30
    assert d["amount_paid"] == d["total_amount"] and d["amount_due"] == 0 and d["payment_status"] == "paid"
    assert int(d["money_rev"]) >= 1, "the discount went through the guarded writer"
    assert mi.check_booking(d) == []


async def test_a_failure_after_the_discount_rolls_the_whole_logged_job_back(db, cleanup, monkeypatch):
    """A1: the discount, the tip and the commission are ONE transaction. Keep the half-logged car (no compensation) and
    prove nothing the transaction wrote stayed behind."""
    center, mgr, rig, phone = await _logged_rig(db, cleanup)

    async def boom(self, *a, **k):
        raise RuntimeError("the tip step failed")

    async def keep(self, booking_id):  # the compensation would delete the car — keep it so the rollback is visible
        return None

    monkeypatch.setattr(BookingService, "_record_tip", boom)
    monkeypatch.setattr(BookingService, "_discard_logged_booking", keep)
    with pytest.raises(RuntimeError):
        await BookingService(db).create_manager_logged_visit(
            _log(rig, phone, discount_amount=50, tip_amount=30, lines=_lines(rig)), manager_id=mgr, manager_center_id=center,
        )
    d = await db.bookings.find_one({"customer_phone": phone})
    assert d is not None, "the car was created before the transaction"
    assert not d.get("manager_discount") and not d.get("tip_amount") and not d.get("money_rev"), "the discount was rolled back"
    assert d["amount_paid"] == d["total_amount"], "…and the bill is still the undiscounted one the manager took"


async def test_a_refused_logged_discount_removes_the_visit(db, cleanup):
    center, mgr, rig, phone = await _logged_rig(db, cleanup)
    with pytest.raises(BadRequestException):
        await BookingService(db).create_manager_logged_visit(
            _log(rig, phone, discount_amount=99999, lines=_lines(rig)), manager_id=mgr, manager_center_id=center,
        )
    assert await db.bookings.count_documents({"customer_phone": phone}) == 0


async def test_the_logged_discount_is_guarded_on_money_rev(db, cleanup):
    center, mgr, rig, phone = await _logged_rig(db, cleanup)
    res = await BookingService(db).create_manager_logged_visit(
        _log(rig, phone, lines=_lines(rig)), manager_id=mgr, manager_center_id=center,
    )
    bid = res["bookings"][0]["id"]
    before = await db.bookings.find_one({"_id": ObjectId(bid)})
    rows = await MoneyService(db).logged_discount([bid], [10.0], mgr)
    assert rows[0]["total_amount"] == before["total_amount"] - 10 and int(rows[0]["money_rev"]) == int(before.get("money_rev") or 0) + 1
    assert rows[0]["amount_paid"] == rows[0]["total_amount"] and rows[0]["amount_due"] == 0
    with pytest.raises(BadRequestException):
        await MoneyService(db).logged_discount([str(ObjectId())], [1.0], mgr)


# -- the tip intent -----------------------------------------------------------------------------------------------------


async def test_the_tip_intent_moves_a_tip_between_the_buckets_and_keeps_the_bill_whole(db, cleanup):
    center, mgr, rig, phone = await _logged_rig(db, cleanup)
    res = await BookingService(db).create_manager_logged_visit(
        _log(rig, phone, lines=_lines(rig)), manager_id=mgr, manager_center_id=center,
    )
    bid = res["bookings"][0]["id"]
    svc = BookingService(db)
    await svc.set_tip(bid, 30, mgr, "manager", center, "cash")
    d = await db.bookings.find_one({"_id": ObjectId(bid)})
    assert d["tip_amount"] == 30 and mi.check_booking(d) == []
    cash1, online1 = d["paid_cash"], d["paid_online"]
    await svc.set_tip(bid, 40, mgr, "manager", center, "online")
    e = await db.bookings.find_one({"_id": ObjectId(bid)})
    assert e["tip_amount"] == 40 and e["tip_method"] == "online" and mi.check_booking(e) == []
    assert round(e["paid_online"] - online1, 2) == 40 and round(cash1 - e["paid_cash"], 2) == 30
    await svc.set_tip(bid, 0, mgr, "manager", center)
    f = await db.bookings.find_one({"_id": ObjectId(bid)})
    assert f["total_amount"] == d["total_amount"] - 30 and f["amount_paid"] == f["total_amount"] and mi.check_booking(f) == []
    # an id that is not a booking: nothing to do
    assert await MoneyService(db).record_tip(str(ObjectId()), [str(ObjectId())], 10, mgr) is None


# -- A10: the pass wash goes back inside the cancel / delete transaction ---------------------------------------------------


async def test_the_pass_wash_goes_back_inside_the_cancel_and_only_once(db):
    s = await fb.rig(db)
    cu = s["cu"]["id"]
    sub = await fb.pass_for(db, cu)
    svc = BookingService(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0], subscription_id=sub)
    assert await fb.remaining(db, sub) == 3
    await fb.slot_in(db, b["id"], 61)
    await svc.cancel_booking(b["id"], fb.cancel(), cu, "customer")
    assert await fb.remaining(db, sub) == 4
    assert (await fb.doc(db, b["id"])).get("consumption_restored") is True
    # the recycle bin cannot hand the same wash back a second time
    await svc.soft_delete_booking(b["id"], (await h.admin(db))["id"])
    assert await fb.remaining(db, sub) == 4


async def test_a_pass_wash_that_cannot_be_given_back_undoes_the_cancel(db, monkeypatch):
    from app.services.subscription_service import UserSubscriptionService

    s = await fb.rig(db)
    cu = s["cu"]["id"]
    sub = await fb.pass_for(db, cu)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0], subscription_id=sub)
    await fb.slot_in(db, b["id"], 61)

    async def boom(self, *a, **k):
        raise RuntimeError("the pass could not be updated")

    monkeypatch.setattr(UserSubscriptionService, "restore_consumption", boom)
    with pytest.raises(RuntimeError):
        await BookingService(db).cancel_booking(b["id"], fb.cancel(), cu, "customer")
    d = await fb.doc(db, b["id"])
    assert d["status"] != "cancelled" and not d.get("consumption_restored"), "the cancel and the flag were rolled back together"
    assert await fb.remaining(db, sub) == 3
    monkeypatch.undo()
    await BookingService(db).cancel_booking(b["id"], fb.cancel(), cu, "customer")  # and a retry now succeeds, once
    assert await fb.remaining(db, sub) == 4


async def test_deleting_a_plan_booking_hands_the_wash_back_in_the_delete_transaction(db, monkeypatch):
    from app.services.subscription_service import UserSubscriptionService

    s = await fb.rig(db)
    cu = s["cu"]["id"]
    sub = await fb.pass_for(db, cu)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0], subscription_id=sub)
    adm = await h.admin(db)

    async def boom(self, *a, **k):
        raise RuntimeError("the pass could not be updated")

    monkeypatch.setattr(UserSubscriptionService, "restore_consumption", boom)
    with pytest.raises(RuntimeError):
        await BookingService(db).soft_delete_booking(b["id"], adm["id"])
    d = await db.bookings.find_one({"_id": ObjectId(b["id"])})
    assert not d.get("is_deleted") and not d.get("consumption_restored")
    monkeypatch.undo()
    await BookingService(db).soft_delete_booking(b["id"], adm["id"])
    assert await fb.remaining(db, sub) == 4


# -- A2: refund due + the pay re-sync are one transaction --------------------------------------------------------------------


async def _paid_online_cancelled(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {"payment_status": "paid", "payment_method": "online", "amount_paid": 500.0}})
    return await db.bookings.find_one({"_id": ObjectId(b["id"])})


async def test_flagging_a_refund_due_is_all_or_nothing_with_the_pay_resync(db, monkeypatch):
    from app.services import payroll_hooks

    car = await _paid_online_cancelled(db)
    cid = str(car["_id"])
    real = payroll_hooks.after_bookings_money_change

    async def boom(*a, **k):
        raise RuntimeError("payroll re-sync failed")

    monkeypatch.setattr(payroll_hooks, "after_bookings_money_change", boom)
    with pytest.raises(RuntimeError):
        await PaymentService(db).flag_refund_due([car], "test")
    assert (await db.bookings.find_one({"_id": car["_id"]}))["payment_status"] == "paid", "the flip was undone with the failed re-sync"
    assert await db.payment_orders.count_documents({"kind": "refund_due", "booking_id": cid}) == 0, "…and no queue row was left behind"
    monkeypatch.setattr(payroll_hooks, "after_bookings_money_change", real)
    assert await PaymentService(db).flag_refund_due([car], "test") == 1  # a retry now works (it used to hit the duplicate row)
    assert (await db.bookings.find_one({"_id": car["_id"]}))["payment_status"] == "refund_due"
    await db.payment_orders.delete_many({"booking_id": cid})


async def test_clearing_a_refund_due_is_all_or_nothing_with_the_pay_resync(db, monkeypatch):
    from app.services import payroll_hooks

    car = await _paid_online_cancelled(db)
    cid = str(car["_id"])
    assert await PaymentService(db).flag_refund_due([car], "test") == 1
    real = payroll_hooks.after_bookings_money_change

    async def boom(*a, **k):
        raise RuntimeError("payroll re-sync failed")

    monkeypatch.setattr(payroll_hooks, "after_bookings_money_change", boom)
    with pytest.raises(RuntimeError):
        await PaymentService(db).clear_refund_due([cid], "restored")
    assert (await db.bookings.find_one({"_id": car["_id"]}))["payment_status"] == "refund_due"
    assert await db.payment_orders.count_documents({"kind": "refund_due", "booking_id": cid, "resolved_at": None}) == 1
    monkeypatch.setattr(payroll_hooks, "after_bookings_money_change", real)
    assert await PaymentService(db).clear_refund_due([cid], "restored") == 1
    assert (await db.bookings.find_one({"_id": car["_id"]}))["payment_status"] == "paid"
    await db.payment_orders.delete_many({"booking_id": cid})


# -- the restored bill --------------------------------------------------------------------------------------------------------


def test_the_bill_of_a_restored_booking_is_computed_in_booking_money():
    car = {"total_amount": 549.0, "wallet_due_carried": 50.0, "platform_earning": 549.0, "amount_paid": 0.0,
           "wallet_applied": 100.0, "payment_status": "refunded", "delete_money_settled": True}
    f = bm.restored_after_delete_fields(car)
    assert f["total_amount"] == 499.0 and f["platform_earning"] == 499.0 and f["wallet_due_carried"] == 0.0 and f["wallet_applied"] == 0.0
    assert f["amount_due"] == 499.0 and f["payment_status"] == "pending" and f["delete_money_settled"] is False


def test_reclaimed_charges_move_what_is_due_with_the_total():
    car = {"total_amount": 400.0, "platform_earning": 400.0, "amount_due": 400.0, "amount_paid": 0.0, "payment_status": "pending",
           "cancellation_charge": 0.0, "payment_method": "cash"}
    f = bm.reclaimed_charge_fields(car, 50.0, ["c1"])
    assert f["total_amount"] == 450.0 and f["platform_earning"] == 450.0 and f["amount_due"] == 450.0 and f["payment_status"] == "pending"
    # a part-paid booking keeps what it has paid; a plan wash with nothing left to pay is paid
    part = {**car, "amount_paid": 100.0, "payment_status": "partially_paid"}
    g = bm.reclaimed_charge_fields(part, 50.0, ["c1"])
    assert g["amount_due"] == 350.0 and g["payment_status"] == "partially_paid"
    plan = {**car, "total_amount": 0.0, "platform_earning": 0.0, "payment_method": "subscription"}
    assert bm.reclaimed_charge_fields(plan, 0.0, [])["payment_status"] == "paid"


async def test_restating_a_bill_goes_through_the_writer_and_bumps_money_rev(db):
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    car = await db.bookings.find_one({"_id": ObjectId(b["id"])})
    rev = int(car.get("money_rev") or 0)
    out = await MoneyService(db).restate_bill(car, {"total_amount": car["total_amount"] + 25, "amount_due": car["total_amount"] + 25})
    d = await db.bookings.find_one({"_id": car["_id"]})
    assert d["total_amount"] == out["total_amount"] and int(d["money_rev"]) == rev + 1 and out["money_rev"] == rev + 1
