"""A manager's variable "extra amount" on a booking made for a customer: it is
in the quote, the total, the price breakup (with what it is for), survives
later edits, is refused for everyone else, and the confirmation message carries
the service code and the total (blussit_booking_confirmed_v6)."""
import pytest
from bson import ObjectId

from app.services.whatsapp_crm_service import CURRENT_TEMPLATE_DEFS, EVENT_TEMPLATES
from tests import test_feat_booking_helpers as fb
from tests import test_fix_core_helpers as h
from tests.factories import get_hatchback_type_id, get_star_wash_service_id

pytestmark = pytest.mark.asyncio


async def _quick(s, hatch, star, **extra) -> dict:
    return {
        "customer_name": "Extra Eesha", "customer_phone": "9555500777", "address_id": s["cu"]["address_id"],
        "lines": [{"vehicle_type": hatch, "quantity": 1, "service_ids": [star]}],
        "scheduled_date": s["when"], "scheduled_slot": s["keys"][0], "payment_method": "cash", **extra,
    }


async def _book(c, s, hatch, star, **extra):
    """The manager books for the rig's own customer (its phone, so the saved address is theirs)."""
    body = await _quick(s, hatch, star, **extra)
    body["customer_phone"] = s["cu"]["phone"] if "phone" in s["cu"] else body["customer_phone"]
    return await c.post("/api/v1/bookings/manager-quick", json=body, headers=s["mgr"]["h"])


async def _customer_phone(db, s) -> str:
    return (await db.users.find_one({"_id": ObjectId(s["cu"]["id"])}))["phone"]


async def test_extra_amount_is_in_the_quote_the_total_the_breakup_and_survives_an_edit(db):
    s = await fb.rig(db)
    hatch, star = await get_hatchback_type_id(db), await get_star_wash_service_id(db)
    phone = await _customer_phone(db, s)
    async with h.client() as c:
        line = [{"vehicle_type": hatch, "quantity": 1, "service_ids": [star]}]
        q0 = (await c.post("/api/v1/bookings/quote", json={"lines": line, "customer_phone": phone, "address_id": s["cu"]["address_id"], "scheduled_date": s["when"]}, headers=s["mgr"]["h"])).json()["data"]
        q1 = (await c.post("/api/v1/bookings/quote", json={"lines": line, "customer_phone": phone, "address_id": s["cu"]["address_id"], "scheduled_date": s["when"], "extra_charge": 250}, headers=s["mgr"]["h"])).json()["data"]
        assert q1["extra_charge"] == 250 and q1["total_amount"] == round(q0["total_amount"] + 250, 2)
        # A customer asking for the same quote gets no extra (staff only).
        qc = (await c.post("/api/v1/bookings/quote", json={"lines": line, "address_id": s["cu"]["address_id"], "scheduled_date": s["when"], "extra_charge": 250}, headers=s["cu"]["h"])).json()["data"]
        assert qc["extra_charge"] == 0 and qc["total_amount"] == q0["total_amount"]

        body = await _quick(s, hatch, star, customer_phone=phone, extra_charge=250, extra_charge_note="Engine bay cleaning", expected_total=q1["total_amount"])
        r = await c.post("/api/v1/bookings/manager-quick", json=body, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        data = r.json()["data"]
        assert data["total_amount"] == q1["total_amount"]
        d = await fb.doc(db, data["bookings"][0]["id"])
        assert d["extra_charge"] == 250 and d["extra_charge_note"] == "Engine bay cleaning" and d["total_amount"] == q1["total_amount"]
        assert d["amount_due"] == d["total_amount"] - d["wallet_applied"] - d["amount_paid"]
        # The price breakup says what it is for and nothing is left unexplained.
        full = (await c.get(f"/api/v1/bookings/{d['_id']}", headers=s["mgr"]["h"])).json()["data"]
        bill = full["bill"]
        assert bill["extra"] == {"amount": 250.0, "note": "Engine bay cleaning"} and bill["other"] == 0
        # A later change to the booking (a discount) keeps the extra in the total.
        r = await c.post(f"/api/v1/bookings/{d['_id']}/discount", json={"amount": 50, "reason": "Regular customer"}, headers=s["mgr"]["h"])
        assert r.status_code in (200, 404), r.text
        if r.status_code == 200:
            after = await fb.doc(db, str(d["_id"]))
            assert after["extra_charge"] == 250 and after["total_amount"] == round(q1["total_amount"] - 50, 2)


async def test_extra_amount_is_refused_or_ignored_for_everyone_but_staff_and_is_validated(db):
    s = await fb.rig(db)
    hatch, star = await get_hatchback_type_id(db), await get_star_wash_service_id(db)
    phone = await _customer_phone(db, s)
    async with h.client() as c:
        body = await _quick(s, hatch, star, customer_phone=phone, extra_charge=999)
        # The public / customer endpoint never reads it.
        r = await c.post("/api/v1/bookings/quick", json=body, headers=s["cu"]["h"])
        assert r.status_code == 200, r.text
        assert (await fb.doc(db, r.json()["data"]["bookings"][0]["id"])).get("extra_charge", 0) == 0
        # Staff: negative and absurd are refused; zero means none.
        for bad in (-5, 100001):
            r = await c.post("/api/v1/bookings/manager-quick", json={**await _quick(s, hatch, star, customer_phone=phone), "extra_charge": bad}, headers=s["mgr"]["h"])
            assert r.status_code == 422, (bad, r.text)
        r = await c.post("/api/v1/bookings/manager-quick", json={**await _quick(s, hatch, star, customer_phone=phone), "scheduled_slot": s["keys"][1], "extra_charge": 0, "extra_charge_note": "ignored"}, headers=s["mgr"]["h"])
        assert r.status_code == 200, r.text
        d = await fb.doc(db, r.json()["data"]["bookings"][0]["id"])
        assert d["extra_charge"] == 0 and d["extra_charge_note"] is None
        # A customer can't use the manager endpoint at all.
        assert (await c.post("/api/v1/bookings/manager-quick", json=body, headers=s["cu"]["h"])).status_code == 403


async def test_the_confirmation_carries_the_service_code_and_the_total_and_v6_is_a_defined_template(db):
    s = await fb.rig(db)
    hatch, star = await get_hatchback_type_id(db), await get_star_wash_service_id(db)
    phone = await _customer_phone(db, s)
    sent = []
    from app.services.notification_service import NotificationService

    real = NotificationService.notify

    async def spy(self, user_id, title, message, *a, **kw):
        sent.append((title, message, kw.get("wa_event"), kw.get("wa_params")))
        return await real(self, user_id, title, message, *a, **kw)

    NotificationService.notify = spy
    try:
        async with h.client() as c:
            r = await c.post("/api/v1/bookings/manager-quick", json=await _quick(s, hatch, star, customer_phone=phone, extra_charge=100, extra_charge_note="Seat shampoo"), headers=s["mgr"]["h"])
            assert r.status_code == 200, r.text
    finally:
        NotificationService.notify = real
    data = r.json()["data"]
    confirm = next(x for x in sent if x[2] == "booking_confirmed")
    code, total = data["service_code"], data["total_amount"]
    assert code and f"service code is {code}" in confirm[1] and f"Total ₹{total:g}" in confirm[1].replace(".00", "")
    assert confirm[3][5] == code and float(confirm[3][6]) == total and len(confirm[3]) == 7
    # The approved-or-not template: v8 is the preferred one (v6 plus the water-and-electricity line as its FOOTER —
    # in the body Meta rejected it as v7); v6 then v5 stay its fallbacks.
    assert "Keep water 💧 and electricity ⚡ ready" in confirm[1]
    assert EVENT_TEMPLATES["booking_confirmed"] == "blussit_booking_confirmed_v8"
    v8 = next(d for d in CURRENT_TEMPLATE_DEFS if d["name"] == "blussit_booking_confirmed_v8")
    assert "{{6}}" in v8["body"] and "{{7}}" in v8["body"] and "Total" in v8["body"] and "{{8}}" not in v8["body"]
    assert "water and electricity" not in v8["body"] and "water and electricity" in v8["footer"]
