"""Shop admin extras: duplicate a product, bulk show/hide/delete, CSV exports, internal order notes."""
import csv
import io

import pytest
from bson import ObjectId

from tests.test_shop_catalog import COLLS, _admin, _customer_headers, _product
from tests.test_shop_orders import MP, _items, _set, gw  # noqa: F401
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio
API = "/api/v1/admin/shop"


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in (*COLLS, "shop_counters", "shop_coupons"):
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()


async def test_duplicate_makes_a_hidden_empty_copy_with_its_own_sku_and_slug(db):
    h = await _admin(db)
    async with _client() as c:
        p = await _product(c, h, name="ZT Wax", stock_qty=9, is_featured=True, images=["/uploads/a.png"])
        r = await c.post(f"{API}/products/{p['id']}/duplicate", headers=h)
        assert r.status_code == 200, r.text
        d = r.json()["data"]
        assert d["name"] == "ZT Wax (Copy)" and d["is_active"] is False and d["stock_qty"] == 0 and d["is_featured"] is False
        assert d["sku"] != p["sku"] and d["slug"] != p["slug"] and d["images"] == ["/uploads/a.png"] and d["price"] == p["price"]
        assert (await c.post(f"{API}/products/{ObjectId()}/duplicate", headers=h)).status_code == 404
        # the copy is not sold until it is shown
        assert [x["name"] for x in (await c.get("/api/v1/shop/products")).json()["data"]] == ["ZT Wax"]


async def test_bulk_hide_show_delete_and_admin_only(db):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a, b = await _product(c, h, name="ZT A"), await _product(c, h, name="ZT B")
        body = lambda action, *ids: {"ids": list(ids), "action": action}
        assert (await c.post(f"{API}/products/bulk", json=body("hide", a["id"], b["id"]), headers=ch)).status_code == 403
        r = await c.post(f"{API}/products/bulk", json=body("hide", a["id"], b["id"]), headers=h)
        assert r.json()["data"]["changed"] == 2 and (await c.get("/api/v1/shop/products")).json()["data"] == []
        assert (await c.post(f"{API}/products/bulk", json=body("show", a["id"]), headers=h)).json()["data"]["changed"] == 1
        assert [x["name"] for x in (await c.get("/api/v1/shop/products")).json()["data"]] == ["ZT A"]
        assert (await c.post(f"{API}/products/bulk", json=body("delete", b["id"]), headers=h)).json()["data"]["changed"] == 1
        assert [x["name"] for x in (await c.get(f"{API}/products", headers=h)).json()["data"]] == ["ZT A"]
        assert (await c.post(f"{API}/products/bulk", json={"ids": [], "action": "hide"}, headers=h)).status_code == 422
        assert (await c.post(f"{API}/products/bulk", json=body("hide", "nope"), headers=h)).status_code == 404


async def test_csv_exports(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="=ZT Evil", price=300, mrp=400, stock_qty=5)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        await c.post(f"{API}/coupons", json={"code": "TENOFF", "title": "Ten Off", "kind": "flat", "value": 10}, headers=h)
        await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod", "coupon_code": "TENOFF"}, headers=ch)
        assert (await c.get(f"{API}/products/export", headers=ch)).status_code == 403
        pr = await c.get(f"{API}/products/export", headers=h)
        assert pr.status_code == 200 and pr.headers["content-type"].startswith("text/csv") and "attachment" in pr.headers["content-disposition"]
        rows = list(csv.DictReader(io.StringIO(pr.text.lstrip("﻿"))))
        assert rows[0]["Name"] == "'=ZT Evil" and rows[0]["Price"] == "300" and rows[0]["Stock"] == "4"  # a leading = is neutralised for Excel
        orr = await c.get(f"{API}/orders/export", headers=h)
        orows = list(csv.DictReader(io.StringIO(orr.text.lstrip("﻿"))))
        assert len(orows) == 1 and orows[0]["Coupon"] == "TENOFF" and orows[0]["Total"] == "290" and orows[0]["Phone"] == MP["phone"]
        assert len(list(csv.DictReader(io.StringIO((await c.get(f"{API}/orders/export?status=cancelled", headers=h)).text.lstrip("﻿"))))) == 0
        assert (await c.get(f"{API}/orders/export?status=bogus", headers=h)).status_code == 422


async def test_internal_order_notes_are_admin_only(db, gw):
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT A", price=300, stock_qty=5)
        await _set(c, h, shipping_fee=0, cod_enabled=True)
        oid = (await c.post("/api/v1/shop/orders", json={"items": _items((a["id"], 1)), "address": MP, "payment_method": "cod"}, headers=ch)).json()["data"]["order"]["id"]
        r = await c.post(f"{API}/orders/{oid}/note", json={"note": "  Customer asked for evening delivery "}, headers=h)
        assert r.status_code == 200 and r.json()["data"]["admin_notes"][0]["text"] == "Customer asked for evening delivery"
        assert (await c.post(f"{API}/orders/{oid}/note", json={"note": ""}, headers=h)).status_code == 422
        assert (await c.post(f"{API}/orders/{oid}/note", json={"note": "x"}, headers=ch)).status_code == 403
        assert (await c.post(f"{API}/orders/{ObjectId()}/note", json={"note": "x"}, headers=h)).status_code == 404
        mine = (await c.get(f"/api/v1/shop/orders/{oid}", headers=ch)).json()["data"]
        assert "admin_notes" not in mine
        assert len((await c.get(f"{API}/orders/{oid}", headers=h)).json()["data"]["admin_notes"]) == 1
