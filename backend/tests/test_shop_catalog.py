"""Shop catalogue: products, stock, offers, reviews and settings - admin API and the public storefront."""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.shop_geo import STATES
from bson import ObjectId

from tests.test_whatsapp_campaigns import _auth, _client

pytestmark = pytest.mark.asyncio

COLLS = ("shop_products", "shop_categories", "shop_offers", "shop_reviews", "shop_stock_moves", "shop_orders", "shop_settings")


@pytest.fixture(autouse=True)
async def _clean(db):
    async def wipe():
        for c in COLLS:
            await db[c].delete_many({})

    await wipe()
    yield
    await wipe()


async def _admin(db):
    admin = await db.users.find_one({"role": "admin"})
    return _auth(str(admin["_id"]), "admin", None, admin.get("token_version", 0))


async def _customer_headers(db):
    from tests.factories import make_customer

    cid = await make_customer(db, name="Rita Shah")
    cust = await db.users.find_one({"_id": ObjectId(cid)})
    return _auth(cid, "customer", None, cust.get("token_version", 0)), cust


async def _product(c, h, **over):
    body = {"name": "ZT Car Polish", "price": 449, "mrp": 549, "stock_qty": 10, "size_label": "500 ml", "weight_grams": 500, **over}
    r = await c.post("/api/v1/admin/shop/products", json=body, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["data"]


async def test_admin_only(db):
    async with _client() as c:
        assert (await c.get("/api/v1/admin/shop/summary")).status_code in (401, 403)
        h, _ = await _customer_headers(db)
        assert (await c.get("/api/v1/admin/shop/summary", headers=h)).status_code == 403
        assert (await c.post("/api/v1/admin/shop/products", json={"name": "x", "price": 1}, headers=h)).status_code == 403


async def test_create_product_slug_sku_opening_stock_and_validation(db):
    h = await _admin(db)
    async with _client() as c:
        p = await _product(c, h)
        assert p["slug"] == "zt-car-polish" and p["sku"].startswith("BLS-") and p["stock_qty"] == 10
        again = await _product(c, h)  # same name: the slug gets a suffix, never collides
        assert again["slug"] == "zt-car-polish-2"
        moves = (await c.get(f"/api/v1/admin/shop/products/{p['id']}/stock-moves", headers=h)).json()["data"]
        assert moves[0]["delta"] == 10 and moves[0]["reason"] == "restock"
        bad = await c.post("/api/v1/admin/shop/products", json={"name": "ZT Cheap", "price": 500, "mrp": 400, "weight_grams": 500}, headers=h)
        assert bad.status_code == 400  # MRP below the selling price
        dup = await c.post("/api/v1/admin/shop/products", json={"name": "ZT Other", "price": 10, "sku": p["sku"], "weight_grams": 500}, headers=h)
        assert dup.status_code == 409


async def test_stock_adjust_is_atomic_and_never_negative(db):
    h = await _admin(db)
    async with _client() as c:
        p = await _product(c, h, stock_qty=5)
        ok = await c.post(f"/api/v1/admin/shop/products/{p['id']}/stock", json={"delta": -3, "reason": "damage"}, headers=h)
        assert ok.json()["data"]["stock_qty"] == 2
        over = await c.post(f"/api/v1/admin/shop/products/{p['id']}/stock", json={"delta": -3, "reason": "damage"}, headers=h)
        assert over.status_code == 409
        assert (await db.shop_products.find_one({"_id": ObjectId(p["id"])}))["stock_qty"] == 2
        zero = await c.post(f"/api/v1/admin/shop/products/{p['id']}/stock", json={"delta": 0}, headers=h)
        assert zero.status_code == 422
        restock = await c.post(f"/api/v1/admin/shop/products/{p['id']}/stock", json={"delta": 20, "reason": "restock", "note": "PO 14"}, headers=h)
        assert restock.json()["data"]["stock_qty"] == 22
        log = (await c.get(f"/api/v1/admin/shop/products/{p['id']}/stock-moves", headers=h)).json()["data"]
        assert [m["delta"] for m in log] == [20, -3, 5] and log[0]["qty_after"] == 22


async def test_storefront_hides_private_fields_and_inactive_products(db):
    h = await _admin(db)
    async with _client() as c:
        live = await _product(c, h, name="ZT Live", stock_qty=3, hsn_code="3405")
        await _product(c, h, name="ZT Hidden", is_active=False)
        await _product(c, h, name="ZT Gone", stock_qty=0)
        rows = (await c.get("/api/v1/shop/products")).json()["data"]
        names = {r["name"] for r in rows}
        assert names == {"ZT Live", "ZT Gone"}
        row = next(r for r in rows if r["name"] == "ZT Live")
        assert row["in_stock"] is True and row["low_stock"] == 3
        for secret in ("stock_qty", "sku", "hsn_code", "gst_rate", "low_stock_threshold"):
            assert secret not in row
        assert next(r for r in rows if r["name"] == "ZT Gone")["in_stock"] is False
        only = (await c.get("/api/v1/shop/products?in_stock=true")).json()["data"]
        assert [r["name"] for r in only] == ["ZT Live"]
        assert (await c.get(f"/api/v1/shop/products/{live['slug']}")).status_code == 200
        assert (await c.get("/api/v1/shop/products/zt-hidden")).status_code == 404


async def test_storefront_search_sort_and_price_filter(db):
    h = await _admin(db)
    async with _client() as c:
        await _product(c, h, name="ZT Shampoo", price=349, tags=["wash"])
        await _product(c, h, name="ZT Polish", price=449)
        await _product(c, h, name="ZT Towels", price=299)
        assert [r["name"] for r in (await c.get("/api/v1/shop/products?q=shampoo")).json()["data"]] == ["ZT Shampoo"]
        assert [r["name"] for r in (await c.get("/api/v1/shop/products?q=wash")).json()["data"]] == ["ZT Shampoo"]  # tag match
        asc = (await c.get("/api/v1/shop/products?sort=price-asc")).json()["data"]
        assert [r["price"] for r in asc] == [299, 349, 449]
        mid = (await c.get("/api/v1/shop/products?min_price=300&max_price=400")).json()["data"]
        assert [r["name"] for r in mid] == ["ZT Shampoo"]
        # regex characters in a search are taken literally (no error, no injection)
        assert (await c.get("/api/v1/shop/products?q=.*(")).status_code == 200


async def test_offers_apply_by_scope_and_window(db):
    h = await _admin(db)
    async with _client() as c:
        cat = (await c.post("/api/v1/admin/shop/categories", json={"name": "ZT Polish Care"}, headers=h)).json()["data"]
        a = await _product(c, h, name="ZT A", price=1000, mrp=None, category_id=cat["id"])
        b = await _product(c, h, name="ZT B", price=1000, mrp=None)
        now = datetime.now(timezone.utc)
        o = await c.post("/api/v1/admin/shop/offers", json={"title": "Polish Week", "badge_text": "20% Off", "kind": "percent", "value": 20, "scope": "category", "target_ids": [cat["id"]]}, headers=h)
        assert o.status_code == 200, o.text
        flat = await c.post("/api/v1/admin/shop/offers", json={"title": "Flat 150", "kind": "flat", "value": 150, "scope": "product", "target_ids": [a["id"]]}, headers=h)
        past = await c.post("/api/v1/admin/shop/offers", json={"title": "Old", "kind": "percent", "value": 50, "ends_at": (now - timedelta(days=1)).isoformat()}, headers=h)
        assert past.status_code == 200
        rows = {r["name"]: r for r in (await c.get("/api/v1/shop/products")).json()["data"]}
        assert rows["ZT A"]["offer_price"] == 800 and rows["ZT A"]["offer_label"] == "20% Off"  # best of the two live offers
        assert rows["ZT B"]["offer_price"] is None  # the expired site-wide offer does not apply
        listed = {x["title"]: x["is_live"] for x in (await c.get("/api/v1/admin/shop/offers", headers=h)).json()["data"]}
        assert listed == {"Polish Week": True, "Flat 150": True, "Old": False}
        assert (await c.post("/api/v1/admin/shop/offers", json={"title": "Too Big", "kind": "percent", "value": 95}, headers=h)).status_code == 400
        assert (await c.post("/api/v1/admin/shop/offers", json={"title": "Empty", "kind": "flat", "value": 10, "scope": "product"}, headers=h)).status_code == 400
        assert (await c.delete(f"/api/v1/admin/shop/offers/{o.json()['data']['id']}", headers=h)).status_code == 200


async def test_suggestions_admin_picks_then_same_category(db):
    h = await _admin(db)
    async with _client() as c:
        cat = (await c.post("/api/v1/admin/shop/categories", json={"name": "ZT Cat"}, headers=h)).json()["data"]
        main = await _product(c, h, name="ZT Main", category_id=cat["id"])
        pick = await _product(c, h, name="ZT Picked")
        await _product(c, h, name="ZT Sibling", category_id=cat["id"])
        await c.put(f"/api/v1/admin/shop/products/{main['id']}", json={"related_ids": [pick["id"]]}, headers=h)
        got = (await c.get(f"/api/v1/shop/products/{main['slug']}")).json()["data"]
        assert [r["name"] for r in got["related"]] == ["ZT Picked", "ZT Sibling"]
        bad = await c.put(f"/api/v1/admin/shop/products/{main['id']}", json={"related_ids": [str(ObjectId())]}, headers=h)
        assert bad.status_code == 400


async def test_reviews_need_a_delivered_order_and_admin_moderates(db):
    h = await _admin(db)
    ch, cust = await _customer_headers(db)
    async with _client() as c:
        p = await _product(c, h)
        url = f"/api/v1/shop/products/{p['slug']}/reviews"
        assert (await c.post(url, json={"rating": 5, "body": "Great"}, headers=ch)).status_code == 400  # never bought it
        await db.shop_orders.insert_one({"customer_id": str(cust["_id"]), "status": "delivered", "items": [{"kind": "product", "id": p["id"]}]})
        ok = await c.post(url, json={"rating": 4, "title": "Good", "body": "Shiny"}, headers=ch)
        assert ok.status_code == 200, ok.text
        assert (await c.post(url, json={"rating": 5}, headers=ch)).status_code == 409  # one review each
        assert (await c.get(url)).json()["data"] == []  # pending reviews are not public
        pending = (await c.get("/api/v1/admin/shop/reviews?status=pending", headers=h)).json()["data"]
        assert len(pending) == 1 and pending[0]["product_name"] == "ZT Car Polish"
        await c.put(f"/api/v1/admin/shop/reviews/{pending[0]['id']}", json={"status": "approved", "admin_reply": "Thank you!"}, headers=h)
        added = await c.post(f"/api/v1/admin/shop/products/{p['id']}/reviews", json={"reviewer_name": "Amit", "rating": 5, "body": "From WhatsApp"}, headers=h)
        assert added.status_code == 200
        shown = (await c.get(url)).json()["data"]
        assert len(shown) == 2 and {r["reply"] for r in shown} == {"Thank you!", None}
        prod = (await c.get(f"/api/v1/shop/products/{p['slug']}")).json()["data"]
        assert prod["rating_avg"] == 4.5 and prod["rating_count"] == 2
        await c.put(f"/api/v1/admin/shop/reviews/{pending[0]['id']}", json={"status": "hidden"}, headers=h)
        assert (await c.get(f"/api/v1/shop/products/{p['slug']}")).json()["data"]["rating_count"] == 1


async def test_settings_gstin_validation_and_public_subset(db):
    h = await _admin(db)
    async with _client() as c:
        s = (await c.get("/api/v1/admin/shop/settings", headers=h)).json()["data"]
        assert s["gstin"] is None and s["legal_name"] == "Blussit"
        assert (await c.put("/api/v1/admin/shop/settings", json={"gstin": "NOTAGSTIN"}, headers=h)).status_code == 400
        ok = await c.put("/api/v1/admin/shop/settings", json={"gstin": "23abcde1234f1z5", "shipping_fee": 60, "cod_enabled": True, "cod_fee": 30}, headers=h)
        assert ok.json()["data"]["gstin"] == "23ABCDE1234F1Z5"
        cleared = await c.put("/api/v1/admin/shop/settings", json={"gstin": ""}, headers=h)
        assert cleared.json()["data"]["gstin"] is None
        pub = (await c.get("/api/v1/shop/settings")).json()["data"]
        assert pub == {"shipping_fee": 60, "free_shipping_above": 499, "cod_enabled": True, "cod_fee": 30, "cancel_fee": 100, "returns_note": "", "return_days": None, "replace_days": None, "delivery_states": STATES}  # no limit set: all of India


async def test_cod_default_backfills_only_products_missing_it(db):
    from app.services.shop_catalog_service import backfill_cod_allowed

    h = await _admin(db)
    async with _client() as c:
        a = await _product(c, h, name="ZT Legacy")
        b = await _product(c, h, name="ZT Already Off", cod_allowed=False)
    await db.shop_products.update_one({"_id": ObjectId(a["id"])}, {"$unset": {"cod_allowed": ""}})  # as if it predates the field
    filled = await backfill_cod_allowed(db)
    assert filled == 1
    assert (await db.shop_products.find_one({"_id": ObjectId(a["id"])}))["cod_allowed"] is True
    assert (await db.shop_products.find_one({"_id": ObjectId(b["id"])}))["cod_allowed"] is False  # an explicit off is never touched
    assert await backfill_cod_allowed(db) == 0  # idempotent


async def test_a_size_can_share_its_content_from_another(db):
    h = await _admin(db)
    async with _client() as c:
        src = await _product(c, h, name="ZT Shampoo 500ml", size_label="500 ml", price=349, option_group="ZT Shampoo",
                              description="Deep-cleans without stripping wax.", highlights=["pH neutral", "Hyper foam"],
                              specs=[{"label": "Fragrance", "value": "Citrus"}], how_to_use="Dilute 1:20.", images=["https://example.com/a.jpg"])
        variant = await _product(c, h, name="ZT Shampoo 1L", size_label="1 L", price=599, mrp=699, option_group="ZT Shampoo", shares_content_from=src["id"])

        # Storefront: the variant reads the source's content, but keeps its own price/size.
        page = (await c.get(f"/api/v1/shop/products/{variant['slug']}")).json()["data"]
        assert page["description"] == "Deep-cleans without stripping wax." and page["highlights"] == ["pH neutral", "Hyper foam"]
        assert page["specs"] == [{"label": "Fragrance", "value": "Citrus"}] and page["how_to_use"] == "Dilute 1:20."
        assert page["images"] == ["https://example.com/a.jpg"]
        assert page["price"] == 599 and page["size_label"] == "1 L"  # never shared
        assert "shares_content_from" not in page  # internal linkage, not a customer's concern

        # The source itself is unaffected and shows its own content as normal.
        src_page = (await c.get(f"/api/v1/shop/products/{src['slug']}")).json()["data"]
        assert src_page["description"] == "Deep-cleans without stripping wax." and src_page["price"] == 349

        # Admin: the variant's OWN fields stay empty (so the editor can tell it's inherited, not owned)...
        admin_rows = (await c.get("/api/v1/admin/shop/products?page_size=50", headers=h)).json()["data"]
        v_row = next(r for r in admin_rows if r["id"] == variant["id"])
        assert v_row["description"] == "" and v_row["highlights"] == []
        # ...while a ready preview of what it would show is attached, plus a thumbnail and the sibling link.
        assert v_row["shared_content"]["description"] == "Deep-cleans without stripping wax."
        assert v_row["shares_content_from_name"] == "ZT Shampoo 500ml"
        assert v_row["thumbnail"] == "https://example.com/a.jpg"
        assert {s["name"] for s in v_row["siblings"]} == {"ZT Shampoo 500ml"}

        # A variant can still override just one field for itself.
        own_desc = await c.put(f"/api/v1/admin/shop/products/{variant['id']}", json={"description": "The bulk refill size."}, headers=h)
        assert own_desc.status_code == 200, own_desc.text
        overridden = (await c.get(f"/api/v1/shop/products/{variant['slug']}")).json()["data"]
        assert overridden["description"] == "The bulk refill size." and overridden["highlights"] == ["pH neutral", "Hyper foam"]  # highlights still shared


async def test_content_source_is_validated_and_cant_chain(db):
    h = await _admin(db)
    async with _client() as c:
        src = await _product(c, h, name="ZT Root")
        leaf = await _product(c, h, name="ZT Leaf", shares_content_from=src["id"])
        ghost = await c.post("/api/v1/admin/shop/products", json={"name": "ZT Ghost", "price": 10, "weight_grams": 500, "shares_content_from": "64b000000000000000000000"}, headers=h)
        assert ghost.status_code == 400
        chained = await c.post("/api/v1/admin/shop/products", json={"name": "ZT Chained", "price": 10, "weight_grams": 500, "shares_content_from": leaf["id"]}, headers=h)
        assert chained.status_code == 400 and "already shares" in chained.json()["message"]
        self_ref = await c.put(f"/api/v1/admin/shop/products/{src['id']}", json={"shares_content_from": src["id"]}, headers=h)
        assert self_ref.status_code == 400


async def test_a_shared_from_product_cannot_be_deleted_out_from_under_its_sizes(db):
    h = await _admin(db)
    async with _client() as c:
        src = await _product(c, h, name="ZT Base")
        leaf = await _product(c, h, name="ZT Dependent", shares_content_from=src["id"])
        assert (await c.delete(f"/api/v1/admin/shop/products/{src['id']}", headers=h)).status_code == 409
        # Bulk delete: the source survives on its own (still needed), the dependent alone is removed.
        only_leaf = await c.post("/api/v1/admin/shop/products/bulk", json={"ids": [leaf["id"]], "action": "delete"}, headers=h)
        assert only_leaf.status_code == 200 and only_leaf.json()["data"]["changed"] == 1
        assert (await db.shop_products.find_one({"_id": ObjectId(src["id"]), "is_deleted": {"$ne": True}})) is not None
        # Detach, then deleting the old source works fine.
        detach = await c.put(f"/api/v1/admin/shop/products/{src['id']}", json={}, headers=h)
        assert detach.status_code == 200
        assert (await c.delete(f"/api/v1/admin/shop/products/{src['id']}", headers=h)).status_code == 200

        # Both a source and its dependent in the SAME batch: nothing is left dangling.
        src2 = await _product(c, h, name="ZT Base 2")
        leaf2 = await _product(c, h, name="ZT Dependent 2", shares_content_from=src2["id"])
        both = await c.post("/api/v1/admin/shop/products/bulk", json={"ids": [src2["id"], leaf2["id"]], "action": "delete"}, headers=h)
        assert both.status_code == 200 and both.json()["data"]["changed"] == 2


async def test_summary_and_category_delete_guard(db):
    h = await _admin(db)
    async with _client() as c:
        cat = (await c.post("/api/v1/admin/shop/categories", json={"name": "ZT Guard"}, headers=h)).json()["data"]
        p = await _product(c, h, name="ZT Low", stock_qty=2, category_id=cat["id"], low_stock_threshold=5)
        await _product(c, h, name="ZT Out", stock_qty=0)
        s = (await c.get("/api/v1/admin/shop/summary", headers=h)).json()["data"]
        assert s["products"] == 2 and s["low_stock"] == 1 and s["out_of_stock"] == 1 and s["stock_value"] == 2 * 449
        assert (await c.delete(f"/api/v1/admin/shop/categories/{cat['id']}", headers=h)).status_code == 409
        assert (await c.delete(f"/api/v1/admin/shop/products/{p['id']}", headers=h)).status_code == 200
        assert (await c.delete(f"/api/v1/admin/shop/categories/{cat['id']}", headers=h)).status_code == 200
        low = (await c.get("/api/v1/admin/shop/products?status=out", headers=h)).json()["data"]
        assert [r["name"] for r in low] == ["ZT Out"]
