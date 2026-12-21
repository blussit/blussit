"""A DISCOUNT NEVER CREDITS THE CUSTOMER'S WALLET (founder 2026-12-20).

A discount recorded after payment only says the customer gave less at the location — an adjustment on our side. Whatever
the booking's status (not started, in progress, completed; unpaid, cash taken, cash handed in, paid online), no discount
path may create a wallet credit or reduce wallet debt:

  * manager / admin Give Discount  (BookingAdjustService.set_discount)
  * the captain's on-the-spot discount  (captain_discount)
  * an admin booking edit that adds a discount  (BookingAdminEditService)
  * a customer edit that re-prices a coupon

Money already paid above the discounted bill: comes off the captain's cash when he holds it; cash the customer simply gave
less of leaves the recorded money RECEIVED with the discount (received == the new total, so Finance counts no phantom
money); only money that arrived online (or wallet balance spent on it) is a `refund_due_amount` for an admin to settle by
hand. Removed-service refunds to the wallet keep their rules."""
import inspect
import re
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.core.exceptions import BadRequestException
from app.schemas.booking_adjust_schema import AdminBookingEditRequest, BookingDiscountRequest, CaptainDiscountRequest, RefundDueResolveRequest
from app.services import booking_adjust_service, booking_admin_edit_service, booking_money as bm
from app.services.booking_adjust_service import BookingAdjustService
from app.services.booking_admin_edit_service import BookingAdminEditService
from app.services.booking_service import BookingService
from app.services.money_service import MoneyService
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.test_captain_due_refresh import _cash_job, _complete

pytestmark = pytest.mark.asyncio

_n = iter(range(1, 10_000))


def _req(amount, **kw):
    return BookingDiscountRequest(amount=amount, reason="Customer paid a little less", **kw)


def _mgr(s, role="manager"):
    return {"id": s["mgr"]["id"], "role": role, "center": s["center_id"]}


async def _admin_actor(db):
    admin = await h.admin(db)
    return {"id": admin["id"], "role": "admin", "center": None}


async def _wallet_state(db, customer_id: str) -> tuple[float, int]:
    return await fb.balance(db, customer_id), await db.customer_wallet_ledger.count_documents({"customer_id": customer_id})


async def _manager_discount(db, s, bid, amount, **kw):
    return await BookingAdjustService(db).set_discount(bid, _req(amount, **kw), _mgr(s))


async def _admin_discount(db, s, bid, amount, **kw):
    return await BookingAdjustService(db).set_discount(bid, _req(amount, **kw), await _admin_actor(db))


async def _admin_edit(db, bid, amount):
    admin = await h.admin(db)
    return await BookingAdminEditService(db).edit(
        bid, AdminBookingEditRequest(manager_discount=amount, reason="Customer paid a little less"), {"id": admin["id"], "role": "admin"},
    )


async def _captain_discount(db, s, bid, amount):
    return await BookingAdjustService(db).captain_discount(
        bid, CaptainDiscountRequest(amount=amount, idempotency_key=f"never-wallet-{next(_n):05d}"),
        {"id": s["cap"]["id"], "role": "captain", "center": s["center_id"]},
    )


async def _cash_taken(db, s):
    """Completed job; the captain took the cash and still holds it."""
    bid, bill = await _cash_job(db, s)
    return bid, bill


async def _cash_handed_in(db, s):
    bid, bill = await _cash_job(db, s)
    await db.bookings.update_one({"_id": ObjectId(bid)}, {"$set": {"captain_cash_returned": bill}})
    return bid, bill


async def _paid_online(db, s):
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.pay_online(db, b["id"])
    return b["id"], bm.total_of(await fb.doc(db, b["id"]))


async def _assigned_unpaid(db, s):
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    return b["id"], bm.total_of(await fb.doc(db, b["id"]))


async def _started_unpaid(db, s):
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await fb.assign(db, b["id"], s)
    await db.bookings.update_one({"_id": ObjectId(b["id"])}, {"$set": {"status": "service_started", "vehicle_verified": True}})
    return b["id"], bm.total_of(await fb.doc(db, b["id"]))


async def _completed_unpaid(db, s):
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    await _complete(db, s, b["id"])
    return b["id"], bm.amount_due(await fb.doc(db, b["id"]))


STATES = {
    "assigned_unpaid": (_assigned_unpaid, "unpaid"),
    "started_unpaid": (_started_unpaid, "unpaid"),
    "completed_unpaid": (_completed_unpaid, "unpaid"),
    "completed_cash_captain_holds": (_cash_taken, "cash_held"),
    "completed_cash_handed_in": (_cash_handed_in, "cash_returned"),
    "paid_online": (_paid_online, "online"),
}
MANAGER_ALLOWED = {"assigned_unpaid", "started_unpaid", "paid_online"}  # a manager discounts before completion; the admin any time


@pytest.mark.parametrize("state", list(STATES))
async def test_admin_discount_never_touches_the_wallet_in_any_state(db, state):
    s = await fb.rig(db)
    make, kind = STATES[state]
    bid, bill = await make(db, s)
    before = await fb.doc(db, bid)
    wallet = await _wallet_state(db, s["cu"]["id"])
    result = await _admin_discount(db, s, bid, 9)
    after = await fb.doc(db, bid)
    assert result["wallet_credit"] == 0
    assert await _wallet_state(db, s["cu"]["id"]) == wallet, "a discount moved the customer's wallet"
    assert not await db.customer_wallet_ledger.find_one({"booking_id": bid, "key": {"$regex": f"^price:{bid}:"}})
    assert after["total_amount"] == pytest.approx(bm.total_of(before) - 9) and after["manager_discount"] == 9
    refund = float(after.get("refund_due_amount") or 0)
    if kind == "online":
        assert refund == 9 and result["refund_due"] == 9
        assert after["amount_paid"] == pytest.approx(bm.total_of(before) - 9) and after["paid_online"] == pytest.approx(bm.total_of(before) - 9)
    else:
        assert refund == 0 and result["refund_due"] == 0
    if kind == "cash_held":
        # the captain's cash follows the bill and received == the new total
        assert result["captain_cash_shift"] == 9
        assert after["captain_cash_collected"] == pytest.approx(bill - 9) and after["paid_cash"] == pytest.approx(bill - 9)
        assert bm.amount_paid_of(after) == pytest.approx(bill - 9) == pytest.approx(bm.total_of(after))
    if kind == "cash_returned":
        # handed-in cash is never touched, yet the received money still equals the new total (nothing phantom)
        assert result["captain_cash_shift"] == 0 and after["captain_cash_collected"] == pytest.approx(bill)
        assert after["paid_cash"] == pytest.approx(bill - 9) and bm.amount_paid_of(after) == pytest.approx(bill - 9)
    if kind == "unpaid":
        assert bm.amount_due(after) == pytest.approx(bm.amount_due(before) - 9)


@pytest.mark.parametrize("state", sorted(MANAGER_ALLOWED))
async def test_manager_discount_never_touches_the_wallet(db, state):
    s = await fb.rig(db)
    bid, _bill = await STATES[state][0](db, s)
    wallet = await _wallet_state(db, s["cu"]["id"])
    result = await _manager_discount(db, s, bid, 9)
    assert result["wallet_credit"] == 0 and await _wallet_state(db, s["cu"]["id"]) == wallet


@pytest.mark.parametrize("state", ["completed_cash_captain_holds", "paid_online", "completed_unpaid"])
async def test_admin_edit_discount_never_touches_the_wallet(db, state):
    s = await fb.rig(db)
    bid, bill = await STATES[state][0](db, s)
    wallet = await _wallet_state(db, s["cu"]["id"])
    out = await _admin_edit(db, bid, 9)
    after = await fb.doc(db, bid)
    assert out["money"]["wallet_credit"] == 0 and await _wallet_state(db, s["cu"]["id"]) == wallet
    if state == "paid_online":
        assert out["money"]["refund_due"] == 9 and after["refund_due_amount"] == 9
    if state == "completed_cash_captain_holds":
        assert after["captain_cash_collected"] == pytest.approx(bill - 9) and after["paid_cash"] == pytest.approx(bill - 9)
        assert bm.amount_paid_of(after) == pytest.approx(bm.total_of(after)) == pytest.approx(bill - 9)


async def test_captain_onspot_discount_never_touches_the_wallet(db):
    await db.settings.delete_many({"key": "pricing_config"})
    s = await fb.rig(db)
    bid, due = await _completed_unpaid(db, s)
    wallet = await _wallet_state(db, s["cu"]["id"])
    await _captain_discount(db, s, bid, 9)
    after = await fb.doc(db, bid)
    assert await _wallet_state(db, s["cu"]["id"]) == wallet and bm.amount_due(after) == pytest.approx(due - 9)
    assert not after.get("refund_due_amount")


async def test_the_wallet_destination_is_a_400_on_every_discount_entry(db):
    s = await fb.rig(db)
    bid, _bill = await _paid_online(db, s)
    for who in (_mgr(s), await _admin_actor(db)):
        with pytest.raises(BadRequestException) as exc:
            await BookingAdjustService(db).set_discount(bid, _req(9, payback="wallet"), who)
        assert exc.value.status_code == 400 and "Never Go To The Customer's Wallet" in exc.value.message
        # a dry run is refused too — the preview never offers it
        with pytest.raises(BadRequestException):
            await BookingAdjustService(db).set_discount(bid, _req(9, payback="wallet", dry_run=True), who)
    async with h.client() as c:
        r = await c.post(f"/api/v1/bookings/{bid}/discount", json={"amount": 9, "reason": "Customer paid less", "payback": "wallet"}, headers=s["mgr"]["h"])
        assert r.status_code == 400 and "Wallet" in r.text
    assert (await fb.doc(db, bid)).get("manager_discount") in (None, 0)


async def test_reported_case_received_equals_total_and_nothing_is_phantom(db):
    """Completed at ₹X with ₹X cash recorded → a ₹9 discount: total, received and the captain's cash all drop by ₹9, the
    wallet is untouched, and the by-method money (what Finance counts) equals the bill."""
    s = await fb.rig(db)
    bid, bill = await _cash_taken(db, s)
    await _admin_discount(db, s, bid, 9)
    d = await fb.doc(db, bid)
    assert bm.total_of(d) == pytest.approx(bill - 9)
    assert bm.amount_paid_of(d) == pytest.approx(bill - 9)
    assert d["captain_cash_collected"] == pytest.approx(bill - 9)
    assert d["paid_cash"] + d.get("paid_online", 0) == pytest.approx(bm.amount_paid_of(d))
    assert await fb.balance(db, s["cu"]["id"]) == 0
    from app.services.captain_cash_reconcile_service import raw_over, raw_received_above_bill

    assert raw_over(d) == 0 and raw_received_above_bill(d) == 0  # the admin's repair has nothing left to find


async def test_group_visit_discount_never_touches_the_wallet(db):
    s = await fb.rig(db)
    async with h.client() as c:
        _gid, ids = await h.group(c, db, s["cu"], s["when"], s["keys"][0], cars=2)
    await fb.pay_online(db, ids)
    wallet = await _wallet_state(db, s["cu"]["id"])
    out = await BookingAdjustService(db).set_discount(ids[0], _req(51, scope="visit"), await _admin_actor(db))
    assert out["wallet_credit"] == 0 and await _wallet_state(db, s["cu"]["id"]) == wallet
    docs = [await fb.doc(db, i) for i in ids]
    assert round(sum(float(d.get("refund_due_amount") or 0) for d in docs), 2) == 51 and out["refund_due"] == 51


async def test_a_plan_covered_booking_has_nothing_to_discount_and_no_wallet_move(db):
    s = await fb.rig(db)
    sub = await fb.pass_for(db, s["cu"]["id"])
    from app.schemas.booking_schema import BookingCreateRequest
    from tests.factories import get_hatchback_type_id, get_star_wash_service_id

    b = await BookingService(db).create_booking(
        s["cu"]["id"], BookingCreateRequest(
            vehicle_type=await get_hatchback_type_id(db), address_id=s["cu"]["address_id"],
            service_ids=[await get_star_wash_service_id(db)], scheduled_date=s["when"], scheduled_slot=s["keys"][0],
            payment_method="subscription", subscription_id=sub), source="app", _allow_pinless=True,
    )
    wallet = await _wallet_state(db, s["cu"]["id"])
    with pytest.raises(Exception):
        await _admin_discount(db, s, b["id"], 10)
    assert await _wallet_state(db, s["cu"]["id"]) == wallet


async def test_lowering_or_removing_a_discount_uses_up_the_refund_due(db):
    s = await fb.rig(db)
    bid, total = await _paid_online(db, s)
    await _admin_discount(db, s, bid, 60)
    assert (await fb.doc(db, bid))["refund_due_amount"] == 60
    await _admin_discount(db, s, bid, 20)  # the discount is lowered by 40: the customer already paid that
    d = await fb.doc(db, bid)
    assert d["refund_due_amount"] == 20 and bm.amount_due(d) == 0 and bm.amount_paid_of(d) == pytest.approx(total - 20)
    await _admin_discount(db, s, bid, 0)
    d = await fb.doc(db, bid)
    assert not d.get("refund_due_amount") and bm.amount_due(d) == 0 and bm.amount_paid_of(d) == pytest.approx(total)
    assert await fb.balance(db, s["cu"]["id"]) == 0


async def test_a_double_tap_is_idempotent_and_adds_no_second_refund(db):
    s = await fb.rig(db)
    bid, _total = await _paid_online(db, s)
    first = await _admin_discount(db, s, bid, 9, idempotency_key="double-tap-0001")
    second = await _admin_discount(db, s, bid, 9, idempotency_key="double-tap-0001")
    assert second["already_applied"] is True and first["refund_due"] == 9
    assert (await fb.doc(db, bid))["refund_due_amount"] == 9
    again = await _admin_discount(db, s, bid, 9)  # the same target without a key: nothing changes either
    assert again["changed"] is False and (await fb.doc(db, bid))["refund_due_amount"] == 9


async def test_a_removed_service_and_the_discount_part_are_both_refunds_due_never_the_wallet(db):
    """An admin edit that BOTH removes a paid service and adds a discount: neither part goes to the wallet (founder 2026-12-21:
    nothing is ever credited automatically) — the whole surplus is a refund due."""
    s = await fb.rig(db)
    b = await fb.book(db, s["cu"], s["when"], s["keys"][0])
    before = await fb.doc(db, b["id"])
    from tests.test_bookedit_admin import other_service

    cheaper = await other_service(db, before["service_ids"][0])
    await fb.pay_online(db, b["id"])
    admin = await h.admin(db)
    out = await BookingAdminEditService(db).edit(
        b["id"], AdminBookingEditRequest(service_ids=[str(cheaper["_id"])], manager_discount=11, reason="Cheaper wash and a goodwill discount"),
        {"id": admin["id"], "role": "admin"},
    )
    after = await fb.doc(db, b["id"])
    price_cut = round(float(before["total_amount"]) - float(after["total_amount"]) - 11, 2)
    assert out["money"]["wallet_credit"] == 0 and await fb.balance(db, s["cu"]["id"]) == 0
    cut = max(0.0, float(before["total_amount"]) - float(after["total_amount"]))
    assert out["money"]["refund_due"] == pytest.approx(cut if price_cut > 0 else min(11, cut))


async def test_admin_can_mark_a_refund_settled_and_nobody_else_can(db):
    s = await fb.rig(db)
    bid, _total = await _paid_online(db, s)
    await _admin_discount(db, s, bid, 9)
    async with h.client() as c:
        url = f"/api/v1/bookings/{bid}/refund-due/resolve"
        body = {"note": "Paid back by UPI"}
        assert (await c.post(url, json=body, headers=s["mgr"]["h"])).status_code == 403
        assert (await c.post(url, json=body, headers=s["cu"]["h"])).status_code == 403
        adm = await h.admin(db)
        assert (await c.post(url, json=body, headers=adm["h"])).status_code == 200
        again = await c.post(url, json=body, headers=adm["h"])
        assert again.status_code == 200 and again.json()["data"]["changed"] is False
    d = await fb.doc(db, bid)
    assert not d.get("refund_due_amount") and d["refund_due_note"] == "Paid back by UPI"
    assert await fb.balance(db, s["cu"]["id"]) == 0
    assert await db.audit_logs.find_one({"action": "SETTLE_REFUND_DUE", "target_id": bid})


async def test_refund_due_is_staff_only(db):
    s = await fb.rig(db)
    bid, _total = await _paid_online(db, s)
    await fb.assign(db, bid, s)
    await _admin_discount(db, s, bid, 9)
    async with h.client() as c:
        mine = (await c.get(f"/api/v1/bookings/{bid}", headers=s["cu"]["h"])).json()["data"]
        job = (await c.get(f"/api/v1/bookings/{bid}", headers=s["cap"]["h"])).json()["data"]
        staff = (await c.get(f"/api/v1/bookings/{bid}", headers=s["mgr"]["h"])).json()["data"]
    for view in (mine, job):
        assert "refund_due_amount" not in view and "refund_due_at" not in view
    assert staff["refund_due_amount"] == 9
    # the admins are told in the app
    adm = await h.admin(db)
    assert await fb.bell(db, adm["id"], f"Refund Due — {staff['booking_number']}")


async def test_the_discount_report_shows_the_refund_due(db):
    from app.services.discount_report_service import report

    s = await fb.rig(db)
    bid, _total = await _paid_online(db, s)
    await _admin_discount(db, s, bid, 9)
    now = datetime.now(timezone.utc)
    out = await report(db, {"$gte": now - timedelta(days=1), "$lt": now + timedelta(days=1)}, service_center_id=s["center_id"])
    assert out["refund_due"]["amount"] == 9 and out["refund_due"]["count"] == 1
    assert out["bookings"]["amount"] == 9  # the discount itself is counted exactly as before


# ---- the scan: no discount code path can reach the wallet --------------------------------------------------------------

_WALLET_CALLS = re.compile(r"wallet\.post\(|CustomerWalletService|credit_wallet|wallet_credit_for_discount|\.payback\(")


def test_discount_code_paths_never_call_the_wallet_directly_and_use_the_one_helper():
    """Static twin of the runtime matrix: the discount entry points reach MoneyService only through
    `settle_after_discount` (which forbids a wallet credit for the discount part), never `on_price_change` directly,
    and never touch a wallet themselves."""
    # 12-21: both per-car writers share ONE function (`_discount_car`), which holds the single settle call.
    shared = inspect.getsource(BookingAdjustService._discount_car)
    assert "settle_after_discount(" in shared and "on_price_change(" not in shared and not _WALLET_CALLS.search(shared)
    for fn in (BookingAdjustService.set_discount, BookingAdjustService.captain_discount):
        source = inspect.getsource(fn)
        assert "_discount_car(" in source, fn.__name__
        assert "on_price_change(" not in source, fn.__name__
        assert not _WALLET_CALLS.search(source), fn.__name__
    admin_money = inspect.getsource(BookingAdminEditService._money)
    assert "settle_after_discount(" in admin_money and "on_price_change(" not in admin_money
    assert not _WALLET_CALLS.search(admin_money)
    edit_source = inspect.getsource(BookingService.edit_booking) if hasattr(BookingService, "edit_booking") else ""
    if edit_source:
        assert "settle_after_discount(" in edit_source and "on_price_change(" not in edit_source
    # the helper itself: a pure discount (default credit_cap=0) can never post a credit
    helper = inspect.getsource(MoneyService.settle_after_discount)
    assert "credit_cap" in helper and "discount_drop" in helper
    # the only wallet.post inside on_price_change is bounded by the non-discount room
    body = inspect.getsource(MoneyService.on_price_change)
    assert "wallet_room" in body and "discount_left" in body
    assert booking_adjust_service.WALLET_REFUSAL == "Discounts Never Go To The Customer's Wallet"
    assert booking_admin_edit_service  # imported to keep the module graph honest


async def test_money_service_never_credits_the_discount_part_directly(db):
    """The helper, called straight: a fully-paid online booking and a ₹70 price cut that IS a discount posts nothing."""
    s = await fb.rig(db)
    bid, total = await _paid_online(db, s)
    before = await fb.doc(db, bid)
    wallet = await _wallet_state(db, s["cu"]["id"])
    money = MoneyService(db)
    result = await money.settle_after_discount(before, {**before, "total_amount": total - 70}, discount_drop=70, credit_cap=None, reason="direct")
    assert result["wallet_credit"] == 0 and result["refund_due"] == 70 and await _wallet_state(db, s["cu"]["id"]) == wallet
    # …and the same cut as a plain price change (a removed service) is ALSO a refund due now — never the wallet (2026-12-21)
    s2 = await fb.rig(db)
    bid2, total2 = await _paid_online(db, s2)
    before2 = await fb.doc(db, bid2)
    plain = await money.on_price_change(before2, {**before2, "total_amount": total2 - 70}, reason="removed service")
    assert plain["wallet_credit"] == 0 and plain["refund_due"] == 70 and await fb.balance(db, s2["cu"]["id"]) == 0


async def test_the_history_report_lists_old_discount_credits_and_writes_nothing(db, monkeypatch):
    from types import SimpleNamespace

    from app.scripts import discount_wallet_credits_report as script

    s = await fb.rig(db)
    bid, _total = await _paid_online(db, s)
    now = datetime.now(timezone.utc)
    base = {"booking_id": bid, "booking_number": "BK-OLD", "customer_id": s["cu"]["id"], "created_at": now, "actor_name": "Old Manager", "actor_role": "manager"}
    await db.booking_adjustments.insert_many([
        {**base, "kind": "discount", "seq": 90, "key": f"old:{bid}:1", "wallet_credit": 40.0, "reason": "Old discount credited the wallet"},
        {**base, "kind": "admin_edit", "seq": 91, "key": f"old:{bid}:2", "wallet_credit": 25.0, "reason": "Edit",
         "changes": [{"field": "manager_discount", "label": "Discount", "from": 0, "to": 25}, {"field": "service_ids", "label": "Services", "from": "a", "to": "b"}]},
        {**base, "kind": "admin_edit", "seq": 92, "key": f"old:{bid}:3", "wallet_credit": 15.0, "reason": "Removed a service",
         "changes": [{"field": "service_ids", "label": "Services", "from": "a", "to": "b"}]},
        {**base, "kind": "discount", "seq": 93, "key": f"old:{bid}:4", "wallet_credit": 0.0, "reason": "No credit"},
    ])
    ledger_before = await db.customer_wallet_ledger.count_documents({})
    rows = await script.report(db, days=30)
    mine = [r for r in rows if r["booking_id"] == bid]
    assert sorted((r["amount"], r["kind"]) for r in mine) == [(25.0, "admin_edit"), (40.0, "discount")]  # the removed-service refund is not a discount credit
    assert next(r for r in mine if r["kind"] == "admin_edit")["mixed"] is True
    assert await db.customer_wallet_ledger.count_documents({}) == ledger_before  # it only reads
    monkeypatch.setattr(script, "settings", SimpleNamespace(mongo_is_local=False, MONGO_URI="mongodb://remote.example/db", MONGO_DB_NAME="x"))
    with pytest.raises(SystemExit) as exc:
        await script.main(allow_remote=False, days=30, limit=None)
    assert "Refusing" in str(exc.value)
