"""Shop delivery: the courier-shaped address, the customer's own address book (apart from booking addresses) and the Delhivery pincode check."""
import pytest

from app.core.config import settings
from app.services import delhivery_service as dlv
from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_orders import ALL, MP, _items, _set, gw  # noqa: F401  (gw is a fixture)
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio

BOOK = "/api/v1/shop/addresses"


def _pin(prepaid="Y", cod="Y", remarks="", city="Indore", state="MP"):
    return {"delivery_codes": [{"postal_code": {"pre_paid": prepaid, "cod": cod, "remarks": remarks, "city": city, "state_code": state}}]}


@pytest.fixture(autouse=True)
async def _clean(db, monkeypatch):
    for c in ALL:
        await db[c].delete_many({})
    dlv.clear_cache()
    monkeypatch.setattr(settings, "DELHIVERY_API_TOKEN", "")
    yield
    dlv.clear_cache()
    for c in ALL:
        await db[c].delete_many({})


@pytest.fixture
def courier(monkeypatch):
    """A pretend Delhivery: set answers per pincode; "down" makes the call fail."""
    answers: dict = {"calls": 0}

    async def fetch(pincode):
        answers["calls"] += 1
        got = answers.get(pincode, _pin())
        if got == "down":
            raise TimeoutError()
        return got

    monkeypatch.setattr(settings, "DELHIVERY_API_TOKEN", "test-token")
    monkeypatch.setattr(dlv, "_fetch", fetch)
    return answers


async def test_address_book_is_the_shops_own(db):
    ch, _ = await _customer_headers(db)
    booking_before = await db.addresses.count_documents({})
    async with _client() as c:
        assert (await c.get(BOOK, headers=ch)).json()["data"] == []
        first = (await c.post(BOOK, headers=ch, json=MP)).json()["data"]
        assert first["is_default"] is True and first["address_type"] == "home"
        again = (await c.post(BOOK, headers=ch, json=MP)).json()["data"]  # a double tap
        assert again["id"] == first["id"]
        office = (await c.post(BOOK, headers=ch, json={**MP, "line1": "404", "address_type": "office", "alt_phone": "9123456780"})).json()["data"]
        assert office["is_default"] is False
        rows = (await c.post(f"{BOOK}/{office['id']}/default", headers=ch)).json()["data"]
        assert [r["id"] for r in rows if r["is_default"]] == [office["id"]] and rows[0]["id"] == office["id"]
        edited = await c.put(f"{BOOK}/{first['id']}", headers=ch, json={**MP, "landmark": "Near Treasure Island"})
        assert edited.json()["data"]["landmark"] == "Near Treasure Island" and edited.json()["data"]["is_default"] is False
        left = (await c.delete(f"{BOOK}/{office['id']}", headers=ch)).json()["data"]
        assert [(r["id"], r["is_default"]) for r in left] == [(first["id"], True)]
    assert await db.addresses.count_documents({}) == booking_before  # booking addresses are never touched


async def test_address_book_is_private_and_limited(db):
    ch, _ = await _customer_headers(db)
    other = await _admin(db)
    async with _client() as c:
        mine = (await c.post(BOOK, headers=ch, json=MP)).json()["data"]
        assert (await c.get(BOOK)).status_code == 401
        assert (await c.get(BOOK, headers=other)).status_code == 403  # staff have no shop address book
        assert (await c.put(f"{BOOK}/not-an-id", headers=ch, json=MP)).status_code == 404
        for n in range(9):
            assert (await c.post(BOOK, headers=ch, json={**MP, "line1": f"Flat {n}"})).status_code == 200
        over = await c.post(BOOK, headers=ch, json={**MP, "line1": "One too many"})
        assert over.status_code == 400 and "up to 10" in over.json()["message"]
        await db.shop_addresses.update_one({"line1": mine["line1"]}, {"$set": {"user_id": "someone-else"}})
        assert (await c.delete(f"{BOOK}/{mine['id']}", headers=ch)).status_code == 404


async def test_address_must_be_courier_ready(db):
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        for bad in ({"line2": ""}, {"line1": ""}, {"phone": "12345"}, {"alt_phone": "123"}, {"pincode": "012345"}, {"address_type": "farm"}, {"line2": " ; % "}):
            assert (await c.post(BOOK, headers=ch, json={**MP, **bad})).status_code == 422, bad
        saved = (await c.post(BOOK, headers=ch, json={**MP, "line1": "Flat No #12; Wing B", "line2": "M&G Road 100% <b>", "landmark": "Opp. #4 \\ Gate"})).json()["data"]
    assert saved["line1"] == "Flat No. 12 Wing B"
    assert saved["line2"] == "M and G Road 100 b"
    assert saved["landmark"] == "Opp. No. 4 Gate"
    assert not any(ch_ in "".join(str(v) for v in saved.values()) for ch_ in "&#%;\\<>")


async def test_courier_decides_where_and_how(db, gw, courier):
    ah = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        await _set(c, ah, cod_enabled=True)
        p = await _product(c, ah, price=500, mrp=None, opening_stock=20)
        order = {"items": _items((p["id"], 1)), "address": MP, "payment_method": "cod"}

        courier["452001"] = _pin(cod="N")
        q = (await c.post("/api/v1/shop/cart/quote", json={"items": _items((p["id"], 1)), "state": MP["state"], "pincode": "452001"})).json()["data"]
        assert q["cod_available"] is False and q["delivery_error"] is None and q["can_order"] is True
        r = await c.post("/api/v1/shop/orders", headers=ch, json=order)
        assert r.status_code == 400 and "Cash on delivery" in r.json()["message"]

        dlv.clear_cache()
        courier["452001"] = {"delivery_codes": []}
        r = await c.post("/api/v1/shop/orders", headers=ch, json={**order, "payment_method": "online"})
        assert r.status_code == 400 and "doesn't deliver" in r.json()["message"]
        assert (await db.shop_orders.count_documents({})) == 0

        dlv.clear_cache()
        courier["452001"] = _pin(remarks="Embargo")
        assert "doesn't deliver" in (await c.post("/api/v1/shop/orders", headers=ch, json=order)).json()["message"]

        dlv.clear_cache()
        courier["452001"] = "down"  # an outage must not stop sales
        r = await c.post("/api/v1/shop/orders", headers=ch, json=order)
        assert r.status_code == 200, r.text
        saved = r.json()["data"]["order"]["address"]
        assert saved["line2"] == "Palasia Main Road" and saved["address_type"] == "home"
        rows = (await c.get("/api/v1/admin/shop/orders/export", headers=ah)).text
        assert "12, Palasia Main Road" in rows


async def test_pincode_lookup(db, courier):
    async with _client() as c:
        got = (await c.get("/api/v1/shop/pincode/452001")).json()["data"]
        assert got == {"pincode": "452001", "checked": True, "deliverable": True, "cod": False, "city": "Indore", "state": "Madhya Pradesh", "message": ""}
        calls = courier["calls"]
        await c.get("/api/v1/shop/pincode/452001")
        assert courier["calls"] == calls  # cached

        courier["110001"] = _pin(city="Delhi", state="DL")
        far = (await c.get("/api/v1/shop/pincode/110001")).json()["data"]
        assert far["deliverable"] is True and far["state"] == "Delhi"  # we ship across India
        await c.put("/api/v1/admin/shop/settings", headers=await _admin(db), json={"delivery_states": ["Madhya Pradesh"]})
        limited = (await c.get("/api/v1/shop/pincode/110001")).json()["data"]
        assert limited["deliverable"] is False and "Madhya Pradesh" in limited["message"]

        courier["452010"] = "down"
        unknown = (await c.get("/api/v1/shop/pincode/452010")).json()["data"]
        assert unknown["checked"] is False and unknown["deliverable"] is True and unknown["city"] == ""
        assert (await c.get("/api/v1/shop/pincode/12")).status_code == 422
