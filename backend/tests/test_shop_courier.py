"""Delhivery booking for shop orders, against a pretend courier: queue and book, parcel maths, retries without double
booking, tracking that moves the order on, cancellation, label, pickup and the admin's new-order alert."""
import re
from datetime import datetime, timedelta, timezone

import pytest
from bson import ObjectId

from app.core.config import settings
from app.services import delhivery_service as dlv
from app.services.shop_catalog_service import now
from app.services.shop_courier_service import ShopCourierService
from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_orders import ALL, MP, _items, _set, gw  # noqa: F401  (gw is a fixture)
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio

ORDERS = "/api/v1/admin/shop/orders"


class FakeCourier:
    def __init__(self):
        self.booked: list[tuple[dict, str]] = []
        self.cancelled: list[str] = []
        self.pickups: list[tuple] = []
        self.fail: list[dlv.CourierError] = []  # raised by the next create calls, in order
        self.cancel_error = None
        self.records: dict[str, dict] = {}
        self.by_ref: dict[str, str] = {}

    async def create_shipment(self, shipment, pickup_location):
        if self.fail:
            raise self.fail.pop(0)
        self.booked.append((shipment, pickup_location))
        waybill = f"WB{len(self.booked):04d}"
        self.by_ref[shipment["order"]] = waybill
        return waybill

    async def track(self, waybills=None, ref=None):
        if ref:
            return [{"AWB": self.by_ref[ref]}] if ref in self.by_ref else []
        return [{"AWB": w, **self.records[w]} for w in waybills if w in self.records]

    async def cancel_shipment(self, waybill):
        if self.cancel_error:
            raise self.cancel_error
        self.cancelled.append(waybill)

    async def sort_code(self, waybill):
        return "IDR/PLD"

    async def label_url(self, waybill):
        return f"https://labels.example/{waybill}.pdf"

    async def request_pickup(self, location, date, time_, count):
        self.pickups.append((location, date, time_, count))
        return "PU1"

    def say(self, waybill, status, kind, where="Indore Hub"):
        self.records[waybill] = {"Status": {"Status": status, "StatusType": kind, "StatusLocation": where, "StatusDateTime": "2026-12-11T10:00:00"},
                                 "Scans": [{"ScanDetail": {"ScanDateTime": "2026-12-11T10:00:00", "Scan": status, "ScannedLocation": where}}], "ExpectedDeliveryDate": "2026-12-13T23:59:00"}


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in ALL:
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()


@pytest.fixture
def courier(monkeypatch):
    fake = FakeCourier()
    monkeypatch.setattr(settings, "DELHIVERY_API_TOKEN", "test-token")

    async def no_pincode_check(pincode):
        return None

    monkeypatch.setattr("app.services.shop_order_service.check_pincode", no_pincode_check)
    monkeypatch.setattr("app.services.shop_courier_service.live_server", lambda: True)  # live references, except where a test says otherwise
    for name in ("create_shipment", "track", "cancel_shipment", "label_url", "request_pickup", "sort_code"):
        monkeypatch.setattr(dlv, name, getattr(fake, name))
    return fake


async def _setup(c, db, *, auto=True, **product):
    ah = await _admin(db)
    await _set(c, ah, cod_enabled=True, pickup_location_name="Blussit Indore", courier_auto_book=auto, address="88 Star Building, Indore")
    p = await _product(c, ah, price=300, mrp=None, opening_stock=50, stock_qty=50, **{"weight_grams": 650, **product})
    ch, cust = await _customer_headers(db)
    return ah, ch, p


async def _cod(c, ch, p, qty=1):
    r = await c.post("/api/v1/shop/orders", headers=ch, json={"items": _items((p["id"], qty)), "address": MP, "payment_method": "cod"})
    assert r.status_code == 200, r.text
    return r.json()["data"]["order"]


async def _get(c, ah, order):
    return (await c.get(f"{ORDERS}/{order['id']}", headers=ah)).json()["data"]


async def test_confirmed_order_is_booked_with_the_products_weight(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db, hsn_code="3405")
        order = await _cod(c, ch, p, qty=2)
        assert "courier_booking" not in order  # internal
        assert (await _get(c, ah, order))["courier_booking"]["state"] == "queued"
        assert courier.booked == []  # booking happens in the background, never inside the customer's request
        await ShopCourierService(db).sweep()
        await ShopCourierService(db).sweep()  # a second pass books nothing more
        assert len(courier.booked) == 1
        sent, pickup = courier.booked[0]
        assert pickup == "Blussit Indore"
        assert sent["order"] == order["order_no"] and sent["payment_mode"] == "COD" and sent["cod_amount"] == order["total"]
        assert sent["weight"] == "1300" and (sent["shipment_length"], sent["shipment_width"], sent["shipment_height"]) == (15, 10, 10)
        assert sent["add"] == "12, Palasia Main Road" and sent["pin"] == "452001" and sent["phone"] == "9876543210" and sent["hsn_code"] == "3405"
        assert "seller_gst_tin" not in sent and "" not in sent.values()  # no GSTIN: nothing about it is sent
        got = await _get(c, ah, order)
        assert got["courier_booking"]["state"] == "booked" and got["shipment"]["tracking_no"] == "WB0001" and got["status"] == "confirmed"
        mine = (await c.get(f"/api/v1/shop/orders/{order['id']}", headers=ch)).json()["data"]
        assert mine["shipment"]["courier"] == "Delhivery" and "courier_booking" not in mine


async def test_product_box_sizes_are_used_and_stay_private(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db, length_cm=8, width_cm=7, height_cm=20)
        public = (await c.get(f"/api/v1/shop/products/{p['slug']}")).json()["data"]
        assert not {"length_cm", "width_cm", "height_cm"} & set(public.get("product", public))
        order = await _cod(c, ch, p, qty=2)
        parcel = (await c.get(f"{ORDERS}/{order['id']}/courier/parcel", headers=ah)).json()["data"]
        assert (parcel["length_cm"], parcel["width_cm"], parcel["height_cm"]) == (8, 7, 40)


async def test_new_product_needs_a_weight(db):
    async with _client() as c:
        ah = await _admin(db)
        r = await c.post("/api/v1/admin/shop/products", json={"name": "No weight", "price": 99}, headers=ah)
        assert r.status_code == 422


async def test_switch_off_means_book_by_hand_with_your_own_box(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db, auto=False)
        order = await _cod(c, ch, p)
        await ShopCourierService(db).sweep()
        assert courier.booked == [] and not (await _get(c, ah, order)).get("courier_booking")
        r = await c.post(f"{ORDERS}/{order['id']}/courier/book", headers=ah, json={"weight_grams": 900, "length_cm": 30})
        assert r.status_code == 200 and r.json()["data"]["courier_booking"]["state"] == "booked"
        sent = courier.booked[0][0]
        assert sent["weight"] == "900" and sent["shipment_length"] == 30 and sent["shipment_width"] == 10
        assert (await c.post(f"{ORDERS}/{order['id']}/courier/book", headers=ah, json={})).status_code == 409
        theirs = (await c.get(f"{ORDERS}/{order['id']}/courier/label/delhivery", headers=ah)).json()["data"]
        assert theirs["url"].endswith("WB0001.pdf")


async def test_auto_booking_needs_a_pickup_name(db):
    async with _client() as c:
        ah = await _admin(db)
        s = (await c.get("/api/v1/admin/shop/settings", headers=ah)).json()["data"]
        assert s["pickup_location_name"] == "Priyanshu" and s["courier_auto_book"] is False and "452001" in s["address"]
        await _set(c, ah, pickup_location_name="")
        r = await c.put("/api/v1/admin/shop/settings", headers=ah, json={"courier_auto_book": True})
        assert r.status_code == 400 and "pickup location" in r.json()["message"]


async def test_refusal_is_flagged_and_outage_retries_without_booking_twice(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db)
        refused = await _cod(c, ch, p)
        courier.fail.append(dlv.CourierError("Delhivery didn't book it: ClientWarehouse matching query does not exist"))
        await ShopCourierService(db).sweep()
        got = await _get(c, ah, refused)
        assert got["courier_booking"]["state"] == "failed" and "ClientWarehouse" in got["needs_attention"]
        assert (await c.post(f"{ORDERS}/{refused['id']}/courier/book", headers=ah, json={})).json()["data"]["courier_booking"]["state"] == "booked"
        assert not (await _get(c, ah, refused)).get("needs_attention")

        slow = await _cod(c, ch, p)
        courier.fail.append(dlv.CourierError("Couldn't reach Delhivery", retry=True))
        await ShopCourierService(db).sweep()
        assert (await _get(c, ah, slow))["courier_booking"]["state"] == "queued"
        courier.by_ref[slow["order_no"]] = "WB-ARRIVED"  # the timed-out request had in fact reached them
        await db.shop_orders.update_one({"_id": ObjectId(slow["id"])}, {"$set": {"courier_booking.next_at": now() - timedelta(minutes=1)}})
        before = len(courier.booked)
        await ShopCourierService(db).sweep()
        got = await _get(c, ah, slow)
        assert got["courier_booking"]["waybill"] == "WB-ARRIVED" and len(courier.booked) == before


async def test_scans_move_the_order_and_collect_cod(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db)
        order = await _cod(c, ch, p)
        await ShopCourierService(db).sweep()
        courier.say("WB0001", "Manifested", "UD")
        await c.post(f"{ORDERS}/{order['id']}/courier/refresh", headers=ah)
        assert (await _get(c, ah, order))["status"] == "confirmed"
        courier.say("WB0001", "In Transit", "UD", "Bhopal Gateway")
        got = (await c.post(f"{ORDERS}/{order['id']}/courier/refresh", headers=ah)).json()["data"]
        assert got["status"] == "shipped" and got["courier_booking"]["location"] == "Bhopal Gateway"
        assert got["shipment"]["expected_delivery"] == "2026-12-13" and got["courier_booking"]["status_at"].endswith("+05:30")
        courier.say("WB0001", "Delivered", "DL")
        out = (await c.post("/api/v1/admin/shop/courier/refresh", headers=ah)).json()["data"]
        assert out == {"checked": 1, "changed": 1}
        got = await _get(c, ah, order)
        assert got["status"] == "delivered" and got["payment"]["status"] == "cod_collected"
        assert [t["status"] for t in got["timeline"]] == ["confirmed", "shipped", "delivered"]


async def test_returning_parcel_is_flagged_not_auto_closed(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db)
        order = await _cod(c, ch, p)
        await ShopCourierService(db).sweep()
        courier.say("WB0001", "In Transit", "RT")
        await c.post(f"{ORDERS}/{order['id']}/courier/refresh", headers=ah)
        got = await _get(c, ah, order)
        assert got["status"] == "shipped" and "returning" in got["needs_attention"]


async def test_cancelling_the_order_withdraws_the_parcel(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db)
        order = await _cod(c, ch, p)
        await ShopCourierService(db).sweep()
        assert (await c.post(f"/api/v1/shop/orders/{order['id']}/cancel", headers=ch, json={})).status_code == 200
        assert courier.cancelled == ["WB0001"]
        assert (await _get(c, ah, order))["courier_booking"]["state"] == "cancelled"

        early = await _cod(c, ch, p)  # cancelled before the worker ever booked it
        await c.post(f"/api/v1/shop/orders/{early['id']}/cancel", headers=ch, json={})
        await ShopCourierService(db).sweep()
        assert len(courier.booked) == 1

        stubborn = await _cod(c, ch, p)
        await ShopCourierService(db).sweep()
        courier.cancel_error = dlv.CourierError("Delhivery didn't cancel it: already picked up")
        await c.post(f"/api/v1/shop/orders/{stubborn['id']}/cancel", headers=ch, json={})
        got = await _get(c, ah, stubborn)
        assert got["status"] == "cancelled" and got["courier_booking"]["state"] == "cancel_failed" and "did not cancel" in got["needs_attention"]


async def test_admin_can_rebook_with_a_new_reference(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db)
        order = await _cod(c, ch, p)
        await ShopCourierService(db).sweep()
        got = (await c.post(f"{ORDERS}/{order['id']}/courier/cancel", headers=ah)).json()["data"]
        assert got["courier_booking"]["state"] == "cancelled" and not got.get("shipment") and got["status"] == "confirmed"
        await c.post(f"{ORDERS}/{order['id']}/courier/book", headers=ah, json={})
        assert courier.booked[-1][0]["order"] == f"{order['order_no']}-2"


async def test_pickup_request_and_admin_alert(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db)
        order = await _cod(c, ch, p)
        note = await db.notifications.find_one({"title": "New shop order", "reference_id": order["id"]})
        assert note and order["order_no"] in note["message"] and "452001" in note["message"] and "Cash on delivery" in note["message"]
        await ShopCourierService(db).sweep()
        summary = (await c.get("/api/v1/admin/shop/courier", headers=ah)).json()["data"]
        assert summary["connected"] and summary["awaiting_pickup"] == 1
        day = (now() + timedelta(days=1)).date().isoformat()
        r = await c.post("/api/v1/admin/shop/courier/pickup", headers=ah, json={"pickup_date": day, "pickup_time": "16:30", "package_count": 1})
        assert r.status_code == 200 and courier.pickups == [("Blussit Indore", day, "16:30:00", 1)]
        old = await c.post("/api/v1/admin/shop/courier/pickup", headers=ah, json={"pickup_date": "2020-01-01", "pickup_time": "16:30", "package_count": 1})
        assert old.status_code == 400
        assert (await c.get("/api/v1/admin/shop/courier", headers=ch)).status_code == 403


async def test_online_order_is_queued_only_once_paid(db, gw, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db)
        r = (await c.post("/api/v1/shop/orders", headers=ch, json={"items": _items((p["id"], 1)), "address": MP, "payment_method": "online"})).json()["data"]
        order = r["order"]
        assert not (await _get(c, ah, order)).get("courier_booking")
        assert await db.notifications.count_documents({"title": "New shop order", "reference_id": order["id"]}) == 0
        pay = gw.capture_for(r["checkout"]["order_id"], order["total"])
        from app.services.shop_order_service import ShopOrderService

        raw = await db.shop_orders.find_one({"_id": ObjectId(order["id"])})
        await ShopOrderService(db).settle_from_webhook(raw, pay)
        await ShopOrderService(db).settle_from_webhook(raw, pay)
        await ShopCourierService(db).sweep()
        assert len(courier.booked) == 1 and courier.booked[0][0]["payment_mode"] == "Prepaid" and courier.booked[0][0]["cod_amount"] == 0
        assert await db.notifications.count_documents({"title": "New shop order", "reference_id": order["id"]}) == 1


def _page(pdf: bytes) -> tuple[int, int]:
    w, h = re.search(rb"/MediaBox \[ ?0 0 ([\d.]+) ([\d.]+)", pdf).groups()
    return round(float(w)), round(float(h))


@pytest.fixture
def drawn(monkeypatch):
    """Every piece of text put on a PDF page, in order."""
    from reportlab.pdfgen.canvas import Canvas

    seen: list[str] = []
    for name in ("drawString", "drawRightString", "drawCentredString"):
        def spy(self, x, y, value, *a, _real=getattr(Canvas, name), **k):
            seen.append(str(value))
            return _real(self, x, y, value, *a, **k)

        monkeypatch.setattr(Canvas, name, spy)
    return seen


async def test_label_is_the_standard_size_with_the_details_we_have(db, courier, drawn):
    async with _client() as c:
        ah, ch, p = await _setup(c, db)
        await _set(c, ah, phone="9111100000", legal_name="Blussit", gstin="23ABCDE1234F1Z5")  # even with a GSTIN saved
        order = await _cod(c, ch, p, qty=2)
        assert (await c.get(f"{ORDERS}/{order['id']}/courier/label", headers=ah)).status_code == 409  # not booked yet
        await ShopCourierService(db).sweep()
        r = await c.get(f"{ORDERS}/{order['id']}/courier/label", headers=ah)
        assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
        text = "\n".join(drawn)
        assert _page(r.content) == (288, 432)  # 4 x 6 inches
        for part in ("DELHIVERY", "COLLECT", f"{int(order['total']):,}", "AWB  WB0001", "IDR/PLD", "452001", "Rita Shah", "12, Palasia Main Road", "9876543210", order["order_no"], "Qty 2", "1300 g", "RETURN TO", "88 Star Building", "9111100000"):
            assert part in text, part
        assert "GST" not in text.upper() and "HSN" not in text.upper() and "23ABCDE" not in text
        a4 = await c.get(f"{ORDERS}/{order['id']}/courier/label?size=a4", headers=ah)
        assert _page(a4.content) == (595, 842)
        assert (await c.get(f"{ORDERS}/{order['id']}/courier/label", headers=ch)).status_code == 403


def test_label_copes_with_long_details_and_missing_ones(drawn):
    from app.services.shop_label_service import build_label

    order = {"order_no": "ORD-000001", "total": 399, "created_at": now(), "payment": {"method": "online"},
             "address": {"name": "A" * 80, "phone": "9876543210", "line1": "B" * 100, "line2": "very long road name " * 7, "city": "Indore", "state": "Madhya Pradesh", "pincode": "452001"},
             "items": [{"name": f"Product number {i} with a rather long name indeed", "size_label": "500 ml", "qty": 1} for i in range(9)], "courier_booking": {"waybill": "1234567890123"}}
    pdf = build_label(order, {})
    text = "\n".join(drawn)
    assert _page(pdf) == (288, 432) and "PREPAID" in text and "+ 7 more items" in text and "RETURN TO" not in text and "COLLECT ₹" not in text
    printed = " ".join(drawn).replace(" ", "")
    street = f"{order['address']['line1']}, {order['address']['line2']}".replace(" ", "")
    assert street in printed  # the whole address, never cut off


async def test_a_test_server_never_uses_a_real_order_number(db, courier, monkeypatch):
    monkeypatch.setattr("app.services.shop_courier_service.live_server", lambda: False)
    async with _client() as c:
        ah, ch, p = await _setup(c, db)
        order = await _cod(c, ch, p)
        await ShopCourierService(db).sweep()
        ref = courier.booked[0][0]["order"]
        assert ref.startswith(f"TEST-{order['order_no']}-") and ref != order["order_no"]
        await c.post(f"{ORDERS}/{order['id']}/courier/cancel", headers=ah)
        await c.post(f"{ORDERS}/{order['id']}/courier/book", headers=ah, json={})
        assert courier.booked[1][0]["order"] == f"{ref}-2"


async def test_low_wallet_balance_is_said_in_plain_words(monkeypatch):
    async def refuse(method, path, **kwargs):
        return {"success": False, "packages": [{"status": "Fail", "remarks": ["Crashing while saving package due to exception 'Prepaid client manifest charge API failed due to insufficient balance'. Package might have been partially saved."]}]}

    monkeypatch.setattr(dlv, "_call", refuse)
    with pytest.raises(dlv.CourierError) as err:
        await dlv.create_shipment({"order": "X"}, "Priyanshu")
    assert "wallet is low on balance" in err.value.message and not err.value.retry


async def test_payload_follows_the_courier_rules(db, courier, monkeypatch):
    async with _client() as c:
        ah, ch, p = await _setup(c, db, name='ZT Towel 16" “Soft” – 2 pack', length_cm=7.6, width_cm=7.2, height_cm=22.9)
        await _cod(c, ch, p)
        await ShopCourierService(db).sweep()
        sent = courier.booked[0][0]
        assert (sent["shipment_length"], sent["shipment_width"], sent["shipment_height"]) == (8, 8, 23)  # whole cm, never smaller
        assert sent["products_desc"].startswith("ZT Towel 16' 'Soft' - 2 pack")
        placed = datetime.strptime(sent["order_date"], "%Y-%m-%d %H:%M:%S")
        india = datetime.now(timezone(timedelta(hours=5, minutes=30))).replace(tzinfo=None)
        assert abs((india - placed).total_seconds()) < 600  # Indian time

    wire: dict = {}

    async def capture(method, path, **kwargs):
        wire.update(kwargs["data"])
        return {"success": True, "packages": [{"status": "Success", "waybill": "1"}]}

    monkeypatch.undo()
    monkeypatch.setattr(dlv, "_call", capture)
    await dlv.create_shipment({**sent, "name": "Zoë"}, "Priyanshu")
    assert wire["format"] == "json" and "\\" not in wire["data"]  # not one backslash goes to the courier


async def test_very_costly_parcel_is_not_booked_without_an_eway_bill(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db, auto=False)
        order = await _cod(c, ch, p)
        await db.shop_orders.update_one({"_id": ObjectId(order["id"])}, {"$set": {"total": 60000}})
        r = await c.post(f"{ORDERS}/{order['id']}/courier/book", headers=ah, json={})
        assert r.status_code == 400 and "e-way bill" in r.json()["message"] and courier.booked == []


async def test_cancel_checks_the_courier_first(db, courier):
    async with _client() as c:
        ah, ch, p = await _setup(c, db)
        order = await _cod(c, ch, p)
        await ShopCourierService(db).sweep()
        courier.say("WB0001", "In Transit", "UD")  # picked up since the last check
        r = await c.post(f"/api/v1/shop/orders/{order['id']}/cancel", headers=ch, json={})
        assert r.status_code == 409 and courier.cancelled == []
        assert (await _get(c, ah, order))["status"] == "shipped"


async def test_address_must_be_in_english_letters(db):
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        assert (await c.post("/api/v1/shop/addresses", headers=ch, json={**MP, "name": "प्रियांशु"})).status_code == 422
        ok = await c.post("/api/v1/shop/addresses", headers=ch, json={**MP, "line2": "St. Mary’s Road – Gate “2”"})
        assert ok.status_code == 200 and ok.json()["data"]["line2"] == "St. Mary's Road - Gate '2'"
