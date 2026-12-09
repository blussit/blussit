"""Storefront sweep fixes: reviews work on real order lines, bill date is Indian time."""
from datetime import datetime, timezone

import pytest

from app.services.shop_invoice_service import invoice_date
from tests.test_shop_catalog import _admin, _customer_headers, _product
from tests.test_shop_invoices_wishlist import _cod_order
from tests.test_shop_orders import gw  # noqa: F401  (fixture)
from tests.test_whatsapp_campaigns import _client

pytestmark = pytest.mark.asyncio


def test_bill_date_is_indian_time():
    # 21:53 UTC on 9 Dec is 03:23 on 10 Dec in India.
    assert invoice_date({"issued_at": datetime(2026, 12, 9, 21, 53, tzinfo=timezone.utc)}) == "10 Dec 2026"
    assert invoice_date({"issued_at": datetime(2026, 12, 9, 21, 53)}) == "10 Dec 2026"  # naive = UTC as read back from Mongo


async def test_review_opens_after_a_real_delivered_order(db, gw):  # noqa: F811
    h = await _admin(db)
    ch, _ = await _customer_headers(db)
    async with _client() as c:
        p = await _product(c, h, name="ZT Rev", price=200, stock_qty=9)
        status = f"/api/v1/shop/products/{p['slug']}/review-status"
        assert (await c.get(status, headers=ch)).json()["data"] == {"can_review": False, "reason": "not_delivered"}
        assert (await c.get(status)).status_code in (401, 403)  # signed-in only
        await _cod_order(c, h, ch, p["id"], qty=1, deliver=False)
        assert (await c.get(status, headers=ch)).json()["data"]["can_review"] is False  # placed, not delivered
        # a delivered order made through the real API (lines hold kind + id, not product_id)
        await _cod_order(c, h, ch, p["id"], qty=1)
        assert (await c.get(status, headers=ch)).json()["data"] == {"can_review": True, "reason": None}
        ok = await c.post(f"/api/v1/shop/products/{p['slug']}/reviews", json={"rating": 5, "body": "Good"}, headers=ch)
        assert ok.status_code == 200, ok.text
        assert (await c.get(status, headers=ch)).json()["data"] == {"can_review": False, "reason": "already_reviewed"}
