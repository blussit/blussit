"""Shop coupons: admin CRUD, the public list, server-side validation and pricing (stacking), atomic redemption and release, invoice line."""
import asyncio
from datetime import timedelta

import pytest
from bson import ObjectId

from app.services import shop_order_service as sos
from app.services.shop_coupon_service import ShopCouponService, rule_text
from app.services.shop_invoice_service import build_invoice_data, render_pdf
from tests.test_shop_catalog import COLLS, _admin, _customer_headers, _product
from tests.test_shop_orders import MP, _items, _set, _sig, _stock, gw  # noqa: F401 - gw is a fixture
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio

ALL = (*COLLS, "shop_collections", "shop_combos", "shop_counters", "shop_coupons")
API = "/api/v1"


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in ALL:
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()


async def _coupon(c, h, **over):
    body = {"code": "SAVE100", "title": "Save 100", "kind": "flat", "value": 100, **over}
    r = await c.post(f"{API}/admin/shop/coupons", json=body, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def _quote(c, items, code, headers=None, **kw):
    r = await c.post(f"{API}/shop/cart/quote", json={"items": items, "coupon_code": code, **kw}, headers=headers or {})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _iso(**delta):
    return (sos.now() + timedelta(**delta)).isoformat()


async def test_admin_crud_unique_code_and_validation(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        assert (await c.get(f"{API}/admin/shop/coupons", headers=ch)).status_code == 403
        assert (await c.get(f"{API}/admin/shop/coupons")).status_code in (401, 403)
        a = await _coupon(c, h, code="save100")
        assert a["code"] == "SAVE100" and a["state"] == "live" and a["used_count"] == 0 and "uses" not in a
        dup = await c.post(f"{API}/admin/shop/coupons", json={"code": "Save100", "title": "Again", "kind": "flat", "value": 5}, headers=h)
        assert dup.status_code == 409  # case-insensitive
        for bad in ({"kind": "percent", "value": 95}, {"scope": "product"}, {"scope": "category", "target_ids": [str(ObjectId())]}, {"kind": "flat", "value": 50, "max_discount": 20},
                    {"starts_at": _iso(days=2), "ends_at": _iso(days=1)}, {"code": "no spaces"}, {"code": "ab"}):
            body = {"code": "OTHER10", "title": "Other", "kind": "flat", "value": 10, **bad}
            assert (await c.post(f"{API}/admin/shop/coupons", json=body, headers=h)).status_code in (400, 422), bad
        upd = await c.put(f"{API}/admin/shop/coupons/{a['id']}", json={"is_active": False, "title": "Renamed"}, headers=h)
        assert upd.json()["data"]["state"] == "off" and upd.json()["data"]["title"] == "Renamed"
        b = await _coupon(c, h, code="B20", kind="percent", value=20, total_limit=5, per_user_limit=1)
        clash = await c.put(f"{API}/admin/shop/coupons/{b['id']}", json={"code": "save100"}, headers=h)
        assert clash.status_code == 409
        cleared = await c.put(f"{API}/admin/shop/coupons/{b['id']}", json={"total_limit": 0, "per_user_limit": None}, headers=h)
        assert cleared.json()["data"]["total_limit"] is None and cleared.json()["data"]["per_user_limit"] is None
        assert (await c.delete(f"{API}/admin/shop/coupons/{a['id']}", headers=h)).status_code == 200
        assert [x["code"] for x in (await c.get(f"{API}/admin/shop/coupons", headers=h)).json()["data"]] == ["B20"]
        await _coupon(c, h, code="SAVE100")  # a deleted code can be created again
        assert (await c.delete(f"{API}/admin/shop/coupons/{ObjectId()}", headers=h)).status_code == 404


async def test_public_list_hides_private_expired_off_and_used_up_and_has_no_counters(db):
    h = await _admin(db)
    async with _client() as c:
        await _coupon(c, h, code="PUB1", is_public=True, min_cart_value=500)
        await _coupon(c, h, code="PRIV1", is_public=False)
        await _coupon(c, h, code="OFF1", is_public=True, is_active=False)
        await _coupon(c, h, code="OLD1", is_public=True, starts_at=_iso(days=-5), ends_at=_iso(days=-1))
        await _coupon(c, h, code="SOON1", is_public=True, starts_at=_iso(days=3))
        used = await _coupon(c, h, code="USED1", is_public=True, total_limit=1)
        await db.shop_coupons.update_one({"_id": ObjectId(used["id"])}, {"$set": {"used_count": 1}})
        out = (await c.get(f"{API}/shop/coupons/public")).json()["data"]
        assert [x["code"] for x in out] == ["PUB1"]
        assert set(out[0]) == {"id", "code", "title", "kind", "value", "max_discount", "min_cart_value", "ends_at", "rule_text"}
        assert out[0]["rule_text"] == "Flat ₹100 off when you spend ₹500 or more."


async def test_rule_text_in_plain_words():
    assert rule_text({"kind": "percent", "value": 10, "max_discount": 150, "min_cart_value": 999, "scope": "all", "per_user_limit": 1}) == "10% off up to ₹150 when you spend ₹999 or more. One use per customer."
    assert rule_text({"kind": "flat", "value": 50, "scope": "product"}, ["Polish"]) == "Flat ₹50 off on Polish."


async def test_quote_flat_percent_cap_and_never_above_the_eligible_amount(db):
    h = await _admin(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        await _set(c, h, shipping_fee=0)
        await _coupon(c, h, code="FLAT100", value=100)
        await _coupon(c, h, code="TEN", kind="percent", value=10)
        await _coupon(c, h, code="TENCAP", kind="percent", value=10, max_discount=20)
        await _coupon(c, h, code="HUGE", value=5000)
        q = await _quote(c, _items((a["id"], 2)), " flat100 ")  # trimmed, any case
        assert q["coupon"] == {"id": q["coupon"]["id"], "code": "FLAT100", "title": "Save 100", "discount": 100} and q["coupon_discount"] == 100 and q["total"] == 500 and q["coupon_error"] is None
        assert (await _quote(c, _items((a["id"], 2)), "ten"))["coupon_discount"] == 60
        assert (await _quote(c, _items((a["id"], 2)), "TENCAP"))["coupon_discount"] == 20
        big = await _quote(c, _items((a["id"], 1)), "HUGE")
        assert big["coupon_discount"] == 299 and big["total"] == 1  # never more than the items, never free
        none = await _quote(c, _items((a["id"], 1)), None)
        assert none["coupon"] is None and none["coupon_error"] is None and none["total"] == 300


async def test_quote_error_messages(db):
    h = await _admin(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        b = await _product(c, h, name="ZT B", price=200, stock_qty=9)
        await _coupon(c, h, code="MIN500", min_cart_value=500)
        await _coupon(c, h, code="OLD", starts_at=_iso(days=-5), ends_at=_iso(days=-1))
        await _coupon(c, h, code="SOON", starts_at=_iso(days=3))
        await _coupon(c, h, code="OFF", is_active=False)
        await _coupon(c, h, code="ONLYB", scope="product", target_ids=[b["id"]])
        gone = await _coupon(c, h, code="GONE")
        await c.delete(f"{API}/admin/shop/coupons/{gone['id']}", headers=h)
        items = _items((a["id"], 1))
        err = lambda code: _quote(c, items, code)
        assert "not valid" in (await err("NOPE"))["coupon_error"]
        assert "not valid" in (await err("OFF"))["coupon_error"] and "not valid" in (await err("GONE"))["coupon_error"]
        assert "expired" in (await err("OLD"))["coupon_error"]
        assert "starts on" in (await err("SOON"))["coupon_error"]
        assert "Add ₹200 more" in (await err("MIN500"))["coupon_error"]
        assert "doesn't apply" in (await err("ONLYB"))["coupon_error"]
        q = await err("MIN500")
        assert q["coupon"] is None and q["coupon_discount"] == 0 and q["total"] == 349  # the cart is still priced without the code
        assert (await _quote(c, _items((a["id"], 1), (b["id"], 1)), "MIN500"))["coupon_discount"] == 100


async def test_scope_category_and_product_only_discount_the_eligible_lines(db):
    h = await _admin(db)
    async with _client() as c:
        cat = (await c.post(f"{API}/admin/shop/categories", json={"name": "ZT Cat"}, headers=h)).json()["data"]
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9, category_id=cat["id"])
        b = await _product(c, h, name="ZT B", price=200, stock_qty=9)
        await _set(c, h, shipping_fee=0)
        await _coupon(c, h, code="CAT50", kind="percent", value=50, scope="category", target_ids=[cat["id"]])
        await _coupon(c, h, code="PROD", kind="percent", value=50, scope="product", target_ids=[b["id"]])
        both = _items((a["id"], 1), (b["id"], 1))
        assert (await _quote(c, both, "CAT50"))["coupon_discount"] == 150
        assert (await _quote(c, both, "PROD"))["coupon_discount"] == 100
        assert "doesn't apply" in (await _quote(c, _items((b["id"], 1)), "CAT50"))["coupon_error"]
        lines = (await _quote(c, both, "CAT50"))["lines"]
        assert {l["name"]: l.get("coupon_share", 0) for l in lines} == {"ZT A": 150, "ZT B": 0}
        # a combo line is only discounted by an all-products coupon
        combo = (await c.post(f"{API}/admin/shop/combos", json={"title": "ZT Kit", "items": [{"product_id": a["id"], "qty": 1}, {"product_id": b["id"], "qty": 1}], "price": 400}, headers=h)).json()["data"]
        assert "doesn't apply" in (await _quote(c, [{"kind": "combo", "id": combo["id"], "qty": 1}], "CAT50"))["coupon_error"]
        await _coupon(c, h, code="ALL10", kind="percent", value=10)
        assert (await _quote(c, [{"kind": "combo", "id": combo["id"], "qty": 1}], "ALL10"))["coupon_discount"] == 40


async def test_coupon_stacks_after_product_offer_and_cart_offer_and_shipping_ignores_it(db):
    h = await _admin(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=500, stock_qty=9)
        await _set(c, h, shipping_fee=50, free_shipping_above=500)
        await c.post(f"{API}/admin/shop/offers", json={"title": "Ten Off", "kind": "percent", "value": 10, "scope": "product", "target_ids": [a["id"]]}, headers=h)  # 500 -> 450 each
        await c.post(f"{API}/admin/shop/offers", json={"title": "Spend 800", "badge_text": "Flat 90 Off", "kind": "flat", "value": 90, "min_cart_value": 800}, headers=h)
        await _coupon(c, h, code="PCT10", kind="percent", value=10)
        one = await _quote(c, _items((a["id"], 1)), "PCT10")
        assert one["subtotal"] == 450 and one["discount"] == 0 and one["coupon_discount"] == 45 and one["shipping_fee"] == 50 and one["total"] == 450 - 45 + 50
        two = await _quote(c, _items((a["id"], 2)), "PCT10")  # 900 -> cart offer 90 -> coupon 10% of 810 = 81
        assert two["subtotal"] == 900 and two["discount"] == 90 and two["coupon_discount"] == 81 and two["shipping_fee"] == 0 and two["total"] == 900 - 90 - 81
        # the free-shipping check is made before the coupon: 810 passes 500 even though 729 would still pass; use a tight threshold
        await _set(c, h, free_shipping_above=800)
        edge = await _quote(c, _items((a["id"], 2)), "PCT10")
        assert edge["shipping_fee"] == 0 and edge["total"] == 729  # coupon did not bring the cart under the free-shipping line
        # min cart is judged on the items after the cart offer (810)
        await _coupon(c, h, code="MIN850", min_cart_value=850)
        assert "Add ₹40 more" in (await _quote(c, _items((a["id"], 2)), "MIN850"))["coupon_error"]


async def test_order_records_the_coupon_redeems_it_and_hides_internals(db, gw):
    h = await _admin(db)
    ch, cust = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=9)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        cp = await _coupon(c, h, code="SAVE100", total_limit=10, per_user_limit=2)
        r = await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 2)), "address": MP, "payment_method": "cod", "coupon_code": "save100"}, headers=ch)
        assert r.status_code == 200, r.text
        o = r.json()["data"]["order"]
        assert o["coupon_code"] == "SAVE100" and o["coupon_discount"] == 100 and o["total"] == 500 and o["status"] == "confirmed"
        assert "coupon_id" not in o and "coupon_redeemed" not in o
        row = await db.shop_coupons.find_one({"_id": ObjectId(cp["id"])})
        assert row["used_count"] == 1 and row["uses"][str(cust["_id"])] == 1
        assert (await c.get(f"{API}/shop/orders/{o['id']}", headers=ch)).json()["data"]["coupon_discount"] == 100
        adm = (await c.get(f"{API}/admin/shop/coupons", headers=h)).json()["data"][0]
        assert adm["used_count"] == 1
        # bad code on create: refused, no stock taken, no order left behind
        before = await _stock(db, a["id"])
        bad = await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod", "coupon_code": "NOPE"}, headers=ch)
        assert bad.status_code == 400 and "not valid" in bad.json()["message"]
        assert await _stock(db, a["id"]) == before and await db.shop_orders.count_documents({}) == 1


async def test_per_user_limit_is_counted_from_orders_and_cancel_gives_the_use_back(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    ch2, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=20)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        cp = await _coupon(c, h, code="ONCE", per_user_limit=1)
        place = lambda hdr: c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod", "coupon_code": "ONCE"}, headers=hdr)
        first = await place(ch)
        assert first.status_code == 200
        again = await place(ch)
        assert again.status_code == 400 and "already used" in again.json()["message"]
        assert "already used" in (await _quote(c, _items((a["id"], 1)), "ONCE", headers=ch))["coupon_error"]
        assert (await _quote(c, _items((a["id"], 1)), "ONCE", headers=ch2))["coupon_error"] is None  # another customer is fine
        assert (await _quote(c, _items((a["id"], 1)), "ONCE"))["coupon_error"] is None  # signed out: checked again at order time
        # cancelling gives the use back, once
        oid = first.json()["data"]["order"]["id"]
        assert (await c.post(f"{API}/shop/orders/{oid}/cancel", json={}, headers=ch)).status_code == 200
        assert (await db.shop_coupons.find_one({"_id": ObjectId(cp["id"])}))["used_count"] == 0
        assert (await c.post(f"{API}/shop/orders/{oid}/cancel", json={}, headers=ch)).status_code == 409
        assert (await db.shop_coupons.find_one({"_id": ObjectId(cp["id"])}))["used_count"] == 0  # not released twice
        assert (await place(ch)).status_code == 200  # usable again


async def test_total_limit_is_atomic_under_a_race(db, gw):
    h = await _admin(db)
    customers = [await _customer_headers(db) for _ in range(4)]
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=20)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        cp = await _coupon(c, h, code="TWO", total_limit=2)
        body = {"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod", "coupon_code": "TWO"}
        res = await asyncio.gather(*[c.post(f"{API}/shop/orders", json=body, headers=hd) for hd, _ in customers])
        codes = sorted(r.status_code for r in res)
        assert codes.count(200) == 2 and all(x in (200, 400, 409) for x in codes)
        assert (await db.shop_coupons.find_one({"_id": ObjectId(cp["id"])}))["used_count"] == 2
        assert await _stock(db, a["id"]) == 18  # a refused order gave its stock back
        assert await db.shop_orders.count_documents({}) == 2
        assert "fully claimed" in (await _quote(c, _items((a["id"], 1)), "TWO"))["coupon_error"]


async def test_per_user_limit_is_atomic_for_one_customer_placing_two_orders_at_once(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=20)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        cp = await _coupon(c, h, code="ONE", per_user_limit=1)
        body = {"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod", "coupon_code": "ONE"}
        res = await asyncio.gather(*[c.post(f"{API}/shop/orders", json=body, headers=ch) for _ in range(3)])
        assert sorted(r.status_code for r in res).count(200) == 1
        assert (await db.shop_coupons.find_one({"_id": ObjectId(cp["id"])}))["used_count"] == 1 and await _stock(db, a["id"]) == 19


async def test_expiry_sweep_and_failed_payment_release_the_coupon_and_a_late_payment_takes_it_again(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=20)
        await _set(c, h, shipping_fee=0)
        cp = await _coupon(c, h, code="SAVE100", total_limit=1)
        used = lambda: db.shop_coupons.find_one({"_id": ObjectId(cp["id"])})
        r = (await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "coupon_code": "SAVE100"}, headers=ch)).json()["data"]
        assert r["order"]["total"] == 200 and r["checkout"]["amount"] == 20000  # Razorpay is asked for the discounted amount
        assert (await used())["used_count"] == 1
        await db.shop_orders.update_many({}, {"$set": {"held_until": sos.now() - timedelta(minutes=1)}})
        assert await sos.ShopOrderService(db).expire_unpaid() == 1
        assert (await used())["used_count"] == 0  # unpaid order expired: the code is not wasted
        # someone else uses the single use, then the late payment of the first order lands: honoured anyway
        ch2, _ = await _customer_headers(db)
        await _set(c, h, cod_enabled=True)
        assert (await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod", "coupon_code": "SAVE100"}, headers=ch2)).status_code == 200
        row = await db.shop_orders.find_one({"order_no": r["order"]["order_no"]})
        await sos.ShopOrderService(db).settle_from_webhook(row, gw.capture_for(r["checkout"]["order_id"], 200))
        assert (await db.shop_orders.find_one({"_id": row["_id"]}))["status"] == "confirmed" and (await used())["used_count"] == 2
        # payment could not be started -> the order is cancelled and the use released
        async def boom(*a, **k):
            raise RuntimeError("gateway down")
        before = (await used())["used_count"]
        import app.services.shop_order_service as m
        orig = m._rzp
        m._rzp = boom
        try:
            fail = await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "coupon_code": "SAVE100"}, headers=ch)
        finally:
            m._rzp = orig
        assert fail.status_code in (400, 409)
        assert (await used())["used_count"] == before


async def test_admin_cancel_releases_the_coupon(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=20)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        cp = await _coupon(c, h, code="SAVE100")
        oid = (await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod", "coupon_code": "SAVE100"}, headers=ch)).json()["data"]["order"]["id"]
        assert (await db.shop_coupons.find_one({"_id": ObjectId(cp["id"])}))["used_count"] == 1
        assert (await c.post(f"{API}/admin/shop/orders/{oid}/cancel", json={"reason": "Out of stock"}, headers=h)).status_code == 200
        assert (await db.shop_coupons.find_one({"_id": ObjectId(cp["id"])}))["used_count"] == 0
        assert (await c.get(f"{API}/admin/shop/orders/{oid}", headers=h)).json()["data"]["coupon_code"] == "SAVE100"  # the order keeps its record


async def test_invoice_shows_the_coupon_and_the_tax_split_uses_the_net_amount(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=590, mrp=700, stock_qty=20, gst_rate=18)
        await _set(c, h, shipping_fee=0, cod_enabled=True, gstin="23ABCDE1234F1Z5", legal_name="Blussit", invoice_prefix="BLS")
        await _coupon(c, h, code="SAVE90", value=90)
        o = (await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod", "coupon_code": "SAVE90"}, headers=ch)).json()["data"]["order"]
        assert o["total"] == 500
        oid = o["id"]
        for s in ("packed", "shipped", "delivered"):
            await c.post(f"{API}/admin/shop/orders/{oid}/status", json={"status": s}, headers=h)
        pdf = await c.get(f"{API}/shop/orders/{oid}/invoice", headers=ch)
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        order = await db.shop_orders.find_one({"_id": ObjectId(oid)})
        data = build_invoice_data(order, order["invoice"])
        assert data["total"] == 500 and data["rows"][0]["net"] == 500 and round(data["rows"][0]["taxable"] + data["rows"][0]["tax"], 2) == 500
        assert order["coupon_discount"] == 90 and order["items"][0]["coupon_share"] == 90
        raw = render_pdf(order, order["invoice"], data)
        assert raw.startswith(b"%PDF")
        import shutil, subprocess
        if shutil.which("pdftotext"):
            text = subprocess.run(["pdftotext", "-layout", "-", "-"], input=raw, capture_output=True).stdout.decode()
            assert "Coupon (SAVE90)" in text and "-₹90" in text


async def test_customer_cannot_inject_a_discount_through_the_request(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=20)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        r = await c.post(f"{API}/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod", "coupon_discount": 250, "total": 1}, headers=ch)
        assert r.status_code == 200 and r.json()["data"]["order"]["total"] == 300 and r.json()["data"]["order"]["coupon_discount"] == 0
