"""Shop (products) routes. Public storefront under /shop, the shop admin under /admin/shop.
Separate from the bookings catalogue; the admin panel shows it as its own "Shop" workspace."""
from typing import Optional

from fastapi import APIRouter, Depends, File, Path, Query, Request, Response, UploadFile
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_current_user, get_db, get_optional_user, require_admin
from app.core.idempotency import run_idempotent
from app.core.permissions import allow_section
from app.core.exceptions import ForbiddenException
from app.core.responses import paginated, success
from app.core.storage import save_video_upload
from app.routes.v1.catalog_routes import upload_catalogue_image
from app.schemas.shop_schema import (
    SavedAddressWrite,
    AdminReviewCreate, CartSync, CouponCreate, CouponUpdate, OfferCreate, OfferUpdate, ProductCreate, ProductUpdate, ReviewCreate, ReviewModerate,
    CourierParcel, PickupRequest, CollectionCreate, CollectionUpdate, ComboCreate, ComboUpdate, HomeBannerCreate, HomeBannerUpdate, OrderCancel, OrderCreate, OrderHelpCreate, OrderHelpReply, OrderNote, ShipmentInfo, OrderStatusChange, ProductBulk, QuoteRequest, VerifyShopPayment,
    ShopCategoryCreate, ShopCategoryUpdate, ShopLiveSwitch, ShopSettingsUpdate, StockAdjust,
)
from app.services.audit_service import AuditService
from app.services.shop_bundle_service import ShopBundleService
from app.services.shop_address_service import ShopAddressService
from app.services.shop_cart_service import ShopCartService
from app.services.shop_catalog_service import ShopCatalogService
from app.services.shop_coupon_service import ShopCouponService
from app.services.shop_courier_service import ShopCourierService
from app.services.shop_invoice_service import ShopInvoiceService
from app.services.shop_order_service import ShopOrderService
from app.services.shop_switch import require_shop_open, set_shop_live, shop_live, shop_open_flag
from app.services.shop_wishlist_service import ShopWishlistService

router = APIRouter(prefix="/shop", tags=["Shop"])
admin_router = APIRouter(prefix="/admin/shop", tags=["Shop Admin"], dependencies=[Depends(require_admin)])
# Reachable by a Supervisor with the matching section permission too (see app.core.permissions) —
# the handful of Orders / Catalogue & Stock routes below, nothing else in this file.
shop_section_router = APIRouter(prefix="/admin/shop", tags=["Shop Admin"])


# ───────────── public storefront ─────────────
@router.get("/categories")
async def storefront_categories(open_: bool = Depends(shop_open_flag), db: AsyncIOMotorDatabase = Depends(get_db)):
    if not open_:
        return success([])
    return success(await ShopCatalogService(db).list_categories(active_only=True))


@router.get("/settings")
async def storefront_settings(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCatalogService(db).public_settings())


@router.get("/products")
async def storefront_products(
    q: str = Query("", max_length=80),
    category: str = Query("", max_length=80),
    sort: str = Query("popular", pattern="^(popular|price-asc|price-desc|newest|rating)$"),
    min_price: float = Query(0, ge=0, le=1_000_000),
    max_price: float = Query(0, ge=0, le=1_000_000),
    in_stock: bool = False,
    featured: bool = False,
    page: int = Query(1, ge=1, le=500),
    page_size: int = Query(24, ge=1, le=60),
    open_: bool = Depends(shop_open_flag),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    if not open_:
        return paginated([], page, page_size, 0)
    rows, total = await ShopCatalogService(db).storefront_list(q, category, sort, min_price, max_price, in_stock, featured, page, page_size)
    return paginated(rows, page, page_size, total)


@router.get("/home-banners")
async def storefront_home_banners(open_: bool = Depends(shop_open_flag), db: AsyncIOMotorDatabase = Depends(get_db)):
    if not open_:
        return success([])
    return success(await ShopBundleService(db).storefront_banners())


@router.get("/collections")
async def storefront_collections(home_only: bool = False, open_: bool = Depends(shop_open_flag), db: AsyncIOMotorDatabase = Depends(get_db)):
    if not open_:
        return success([])
    return success(await ShopBundleService(db).storefront_collections(home_only))


@router.get("/collections/{slug}", dependencies=[Depends(require_shop_open)])
async def storefront_collection(slug: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopBundleService(db).storefront_collection(slug))


@router.get("/combos")
async def storefront_combos(open_: bool = Depends(shop_open_flag), db: AsyncIOMotorDatabase = Depends(get_db)):
    if not open_:
        return success([])
    return success(await ShopBundleService(db).storefront_combos())


@router.get("/combos/{slug}", dependencies=[Depends(require_shop_open)])
async def storefront_combo(slug: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopBundleService(db).storefront_combo(slug))


async def _customer(db: AsyncIOMotorDatabase, current_user: CurrentUser) -> dict:
    from bson import ObjectId
    user = await db.users.find_one({"_id": ObjectId(current_user.id)})
    if not user or user.get("role") != "customer":
        raise ForbiddenException("Please sign in with a customer account to order")
    return user


@router.post("/cart/quote", dependencies=[Depends(require_shop_open)])
async def cart_quote(payload: QuoteRequest, current_user: Optional[CurrentUser] = Depends(get_optional_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Prices a cart from the database (the browser only says what and how many) and checks stock, the delivery address and an optional coupon code.
    A signed-in customer also gets the per-customer coupon limit checked."""
    return success(await ShopOrderService(db).quote(payload, current_user.id if current_user and current_user.role == "customer" else None))


@router.put("/cart", dependencies=[Depends(require_shop_open)])
async def sync_cart(payload: CartSync, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """The browser's own copy of the cart, mirrored here purely so the admin's cart-recovery list
    has something to show — this never prices or reserves anything."""
    user = await _customer(db, current_user)
    await ShopCartService(db).sync(str(user["_id"]), payload.items)
    return success(None)


@router.get("/pincode/{pincode}")
async def pincode_lookup(pincode: str = Path(pattern=r"^[1-9]\d{5}$"), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Whether the shop can deliver to a pincode, with its city and state for the address form."""
    return success(await ShopOrderService(db).pincode_info(pincode))


# ───────────── the customer's delivery addresses (not the booking addresses) ─────────────
@router.get("/addresses")
async def my_addresses(current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await _customer(db, current_user)
    return success(await ShopAddressService(db).for_user(current_user.id))


@router.post("/addresses")
async def add_address(payload: SavedAddressWrite, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await _customer(db, current_user)
    return success(await ShopAddressService(db).create(current_user.id, payload), "Address saved")


@router.put("/addresses/{address_id}")
async def edit_address(address_id: str, payload: SavedAddressWrite, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await _customer(db, current_user)
    return success(await ShopAddressService(db).update(current_user.id, address_id, payload), "Address saved")


@router.post("/addresses/{address_id}/default")
async def default_address(address_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await _customer(db, current_user)
    return success(await ShopAddressService(db).make_default(current_user.id, address_id), "Default address updated")


@router.delete("/addresses/{address_id}")
async def remove_address(address_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await _customer(db, current_user)
    return success(await ShopAddressService(db).delete(current_user.id, address_id), "Address deleted")


@router.get("/coupons/public")
async def public_coupons(open_: bool = Depends(shop_open_flag), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Active coupons the admin marked public (private codes are never listed). No usage counters."""
    if not open_:
        return success([])
    return success(await ShopCouponService(db).public_list())


@router.get("/offers/public")
async def public_offers(open_: bool = Depends(shop_open_flag), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Live automatic offers in plain words (no code needed)."""
    if not open_:
        return success([])
    return success(await ShopCouponService(db).public_offers())


@router.post("/orders", dependencies=[Depends(require_shop_open)])
async def create_order(
    request: Request,
    payload: OrderCreate,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    # A double-click / retry must not take stock and a coupon twice or open two Razorpay orders.
    async def _create():
        return success(await ShopOrderService(db).create(await _customer(db, current_user), payload), "Order placed")

    return await run_idempotent(
        db, header_key=request.headers.get("idempotency-key"), scope=current_user.id, route="shop.orders.create",
        body=payload.model_dump(mode="json"), fn=_create,
    )


@router.get("/orders")
async def my_orders(current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopOrderService(db).my_orders(current_user.id))


@router.get("/orders/{order_id}")
async def my_order(order_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopOrderService(db).my_order(current_user.id, order_id))


@router.get("/orders/last-address/me")
async def last_address(current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopOrderService(db).last_address(current_user.id))


@router.get("/orders/{order_id}/invoice")
async def my_invoice(order_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    pdf, name = await ShopInvoiceService(db).pdf_for(order_id, customer_id=current_user.id)
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store"})


@router.get("/wishlist")
async def my_wishlist(open_: bool = Depends(shop_open_flag), current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    if not open_:
        return success({"ids": [], "products": []})
    svc = ShopWishlistService(db)
    return success({"ids": await svc.ids(current_user.id), "products": await svc.products(current_user.id)})


@router.get("/wishlist/ids")
async def my_wishlist_ids(open_: bool = Depends(shop_open_flag), current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    if not open_:
        return success([])
    return success(await ShopWishlistService(db).ids(current_user.id))


@router.put("/wishlist/{product_id}", dependencies=[Depends(require_shop_open)])
async def wishlist_add(product_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopWishlistService(db).add(current_user.id, product_id))


@router.delete("/wishlist/{product_id}")
async def wishlist_remove(product_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopWishlistService(db).remove(current_user.id, product_id))


@router.post("/orders/{order_id}/verify-payment")
async def verify_order_payment(order_id: str, payload: VerifyShopPayment, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopOrderService(db).verify_payment(await _customer(db, current_user), order_id, payload), "Payment received")


@router.post("/orders/{order_id}/cancel")
async def cancel_my_order(order_id: str, payload: OrderCancel, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopOrderService(db).cancel(order_id, payload.reason, actor="customer", customer_id=current_user.id)
    return success(await ShopOrderService(db).my_order(current_user.id, order_id), "Order cancelled")


@router.post("/orders/{order_id}/help")
async def order_help(order_id: str, payload: OrderHelpCreate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """The customer asks the team about one order; the reply shows on the order page."""
    return success(await ShopOrderService(db).ask_for_help(current_user.id, order_id, payload), "We have your message")


@router.get("/products/{slug}", dependencies=[Depends(require_shop_open)])
async def storefront_product(slug: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    product = await ShopCatalogService(db).storefront_get(slug)
    product["offers_here"] = await ShopCouponService(db).for_product(product["id"])
    return success(product)


@router.get("/products/{slug}/reviews", dependencies=[Depends(require_shop_open)])
async def storefront_reviews(slug: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    svc = ShopCatalogService(db)
    prod = await svc.storefront_get(slug)
    return success(await svc.list_reviews(prod["id"]))


@router.get("/products/{slug}/review-status", dependencies=[Depends(require_shop_open)])
async def storefront_review_status(slug: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    if current_user.role != "customer":
        return success({"can_review": False, "reason": "not_customer"})
    return success(await ShopCatalogService(db).review_status(slug, current_user.id))


@router.post("/products/{slug}/reviews", dependencies=[Depends(require_shop_open)])
async def storefront_add_review(slug: str, payload: ReviewCreate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    if current_user.role != "customer":
        raise ForbiddenException("Only customers can review products")
    from bson import ObjectId
    user = await db.users.find_one({"_id": ObjectId(current_user.id)})
    await ShopCatalogService(db).customer_review(slug, user, payload)
    return success(None, "Thanks! Your review will show once it is approved.")


# ───────────── admin ─────────────
async def _audit(db: AsyncIOMotorDatabase, user: CurrentUser, action: str, entity: str, entity_id: str, details: Optional[dict] = None):
    await AuditService(db).log_action(user.id, user.role, action, entity, entity_id, details or {})


@admin_router.get("/summary")
async def admin_summary(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCatalogService(db).summary())


@admin_router.get("/carts")
async def admin_carts(page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100), db: AsyncIOMotorDatabase = Depends(get_db)):
    rows, total = await ShopCartService(db).admin_list(page, page_size)
    return paginated(rows, page, page_size, total)


@admin_router.post("/carts/{customer_id}/remind")
async def admin_remind_cart(customer_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCartService(db).send_reminder(customer_id, current_user.id, current_user.role, current_user.service_center_id)
    await _audit(db, current_user, "SHOP_CART_REMINDER_SENT", "shop_carts", customer_id)
    return success(out, "Reminder sent on WhatsApp")


# Reuse the bookings catalogue's validated image uploader (JPG/PNG/WebP up to 5 MB, real-image check).
admin_router.post("/image")(upload_catalogue_image)


@admin_router.post("/video")
async def upload_product_video(file: UploadFile = File(...), current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """One short product video: MP4 or WebM, up to 30 MB. The URL goes into the product's media list."""
    from app.controllers.upload_controller import UploadController

    await UploadController(db)._count_upload(current_user.id)
    return success({"url": await save_video_upload(file)}, "Video uploaded")


@shop_section_router.get("/categories", dependencies=[Depends(allow_section("shop_inventory", "view"))])
async def admin_categories(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCatalogService(db).list_categories(active_only=False))


@shop_section_router.post("/categories", dependencies=[Depends(allow_section("shop_inventory", "edit"))])
async def admin_create_category(payload: ShopCategoryCreate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).create_category(payload)
    await _audit(db, current_user, "SHOP_CREATE_CATEGORY", "shop_categories", out["id"], {"name": out["name"]})
    return success(out, "Category added")


@shop_section_router.put("/categories/{category_id}", dependencies=[Depends(allow_section("shop_inventory", "edit"))])
async def admin_update_category(category_id: str, payload: ShopCategoryUpdate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).update_category(category_id, payload)
    await _audit(db, current_user, "SHOP_UPDATE_CATEGORY", "shop_categories", category_id, payload.model_dump(exclude_unset=True))
    return success(out, "Category updated")


@shop_section_router.delete("/categories/{category_id}", dependencies=[Depends(allow_section("shop_inventory", "edit"))])
async def admin_delete_category(category_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopCatalogService(db).delete_category(category_id)
    await _audit(db, current_user, "SHOP_DELETE_CATEGORY", "shop_categories", category_id)
    return success(None, "Category deleted")


@shop_section_router.get("/products", dependencies=[Depends(allow_section("shop_inventory", "view"))])
async def admin_products(
    q: str = Query("", max_length=80),
    category_id: str = Query("", max_length=40),
    status: str = Query("", pattern="^(|active|hidden|out|low)$"),
    page: int = Query(1, ge=1, le=1000),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    rows, total = await ShopCatalogService(db).admin_list_products(q, category_id, status, page, page_size)
    return paginated(rows, page, page_size, total)


def _csv(rows: list[dict], name: str, empty_headers: list[str]) -> Response:
    import csv
    import io
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0].keys()) if rows else empty_headers)
    w.writeheader()
    for r in rows:  # a leading = + - @ would be run as a formula by Excel; make it plain text
        w.writerow({k: ("'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@") else v) for k, v in r.items()})
    return Response("\ufeff" + buf.getvalue(), media_type="text/csv; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store"})


@shop_section_router.get("/products/export", dependencies=[Depends(allow_section("shop_inventory", "view"))])
async def admin_export_products(db: AsyncIOMotorDatabase = Depends(get_db)):
    from datetime import date
    return _csv(await ShopCatalogService(db).export_products(), f"blussit-products-{date.today()}.csv", ["SKU", "Name"])


@shop_section_router.post("/products/bulk", dependencies=[Depends(allow_section("shop_inventory", "edit"))])
async def admin_bulk_products(payload: ProductBulk, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    n = await ShopCatalogService(db).bulk_products(payload.ids, payload.action)
    await _audit(db, current_user, "SHOP_BULK_PRODUCTS", "shop_products", "bulk", {"action": payload.action, "count": n})
    return success({"changed": n}, f"{n} product{'s' if n != 1 else ''} updated")


@shop_section_router.post("/products/{product_id}/duplicate", dependencies=[Depends(allow_section("shop_inventory", "edit"))])
async def admin_duplicate_product(product_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).duplicate_product(product_id, current_user.id)
    await _audit(db, current_user, "SHOP_DUPLICATE_PRODUCT", "shop_products", out["id"], {"from": product_id})
    return success(out, "Copy added (hidden, no stock)")


@shop_section_router.get("/products/{product_id}", dependencies=[Depends(allow_section("shop_inventory", "view"))])
async def admin_product(product_id: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCatalogService(db).admin_get_product(product_id))


@shop_section_router.post("/products", dependencies=[Depends(allow_section("shop_inventory", "edit"))])
async def admin_create_product(payload: ProductCreate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).create_product(payload, current_user.id)
    await _audit(db, current_user, "SHOP_CREATE_PRODUCT", "shop_products", out["id"], {"name": out["name"], "price": out["price"]})
    return success(out, "Product added")


@shop_section_router.put("/products/{product_id}", dependencies=[Depends(allow_section("shop_inventory", "edit"))])
async def admin_update_product(product_id: str, payload: ProductUpdate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).update_product(product_id, payload)
    await _audit(db, current_user, "SHOP_UPDATE_PRODUCT", "shop_products", product_id, {"fields": sorted(payload.model_dump(exclude_unset=True))})
    return success(out, "Product updated")


@shop_section_router.delete("/products/{product_id}", dependencies=[Depends(allow_section("shop_inventory", "edit"))])
async def admin_delete_product(product_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopCatalogService(db).delete_product(product_id)
    await _audit(db, current_user, "SHOP_DELETE_PRODUCT", "shop_products", product_id)
    return success(None, "Product deleted")


@shop_section_router.post("/products/{product_id}/stock", dependencies=[Depends(allow_section("shop_inventory", "edit"))])
async def admin_adjust_stock(product_id: str, payload: StockAdjust, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).adjust_stock(product_id, payload, current_user.id)
    await _audit(db, current_user, "SHOP_ADJUST_STOCK", "shop_products", product_id, {"delta": payload.delta, "reason": payload.reason})
    return success(out, "Stock updated")


@shop_section_router.get("/products/{product_id}/stock-moves", dependencies=[Depends(allow_section("shop_inventory", "view"))])
async def admin_stock_moves(product_id: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCatalogService(db).stock_moves(product_id))


@admin_router.get("/offers")
async def admin_offers(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCatalogService(db).list_offers())


@admin_router.post("/offers")
async def admin_create_offer(payload: OfferCreate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).create_offer(payload)
    await _audit(db, current_user, "SHOP_CREATE_OFFER", "shop_offers", out["id"], {"title": out["title"]})
    return success(out, "Offer added")


@admin_router.put("/offers/{offer_id}")
async def admin_update_offer(offer_id: str, payload: OfferUpdate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).update_offer(offer_id, payload)
    await _audit(db, current_user, "SHOP_UPDATE_OFFER", "shop_offers", offer_id, payload.model_dump(exclude_unset=True, mode="json"))
    return success(out, "Offer updated")


@admin_router.delete("/offers/{offer_id}")
async def admin_delete_offer(offer_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopCatalogService(db).delete_offer(offer_id)
    await _audit(db, current_user, "SHOP_DELETE_OFFER", "shop_offers", offer_id)
    return success(None, "Offer deleted")


@admin_router.get("/coupons")
async def admin_coupons(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCouponService(db).admin_list())


@admin_router.post("/coupons")
async def admin_create_coupon(payload: CouponCreate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCouponService(db).create(payload)
    await _audit(db, current_user, "SHOP_CREATE_COUPON", "shop_coupons", out["id"], {"code": out["code"]})
    return success(out, "Coupon added")


@admin_router.put("/coupons/{coupon_id}")
async def admin_update_coupon(coupon_id: str, payload: CouponUpdate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCouponService(db).update(coupon_id, payload)
    await _audit(db, current_user, "SHOP_UPDATE_COUPON", "shop_coupons", coupon_id, payload.model_dump(exclude_unset=True, mode="json"))
    return success(out, "Coupon updated")


@admin_router.delete("/coupons/{coupon_id}")
async def admin_delete_coupon(coupon_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopCouponService(db).delete(coupon_id)
    await _audit(db, current_user, "SHOP_DELETE_COUPON", "shop_coupons", coupon_id)
    return success(None, "Coupon deleted")


@admin_router.get("/reviews")
async def admin_reviews(
    status: str = Query("", pattern="^(|pending|approved|hidden)$"),
    product_id: str = Query("", max_length=40),
    page: int = Query(1, ge=1, le=1000),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    rows, total = await ShopCatalogService(db).admin_list_reviews(status, product_id, page, page_size)
    return paginated(rows, page, page_size, total)


@admin_router.post("/products/{product_id}/reviews")
async def admin_add_review(product_id: str, payload: AdminReviewCreate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).admin_add_review(product_id, payload)
    await _audit(db, current_user, "SHOP_ADD_REVIEW", "shop_reviews", out["id"], {"product_id": product_id})
    return success(out, "Review added")


@admin_router.put("/reviews/{review_id}")
async def admin_moderate_review(review_id: str, payload: ReviewModerate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).moderate_review(review_id, payload)
    await _audit(db, current_user, "SHOP_MODERATE_REVIEW", "shop_reviews", review_id, payload.model_dump(exclude_unset=True))
    return success(out, "Review updated")


@admin_router.delete("/reviews/{review_id}")
async def admin_delete_review(review_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopCatalogService(db).delete_review(review_id)
    await _audit(db, current_user, "SHOP_DELETE_REVIEW", "shop_reviews", review_id)
    return success(None, "Review deleted")


@admin_router.get("/live")
async def admin_get_live(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success({"shop_live": await shop_live(db)})


@admin_router.put("/live")
async def admin_set_live(payload: ShopLiveSwitch, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    before = await shop_live(db)
    live = await set_shop_live(db, payload.live, current_user.id)
    if before != live:
        await _audit(db, current_user, "SHOP_LIVE" if live else "SHOP_OFFLINE", "shop_settings", "shop_switch", {"shop_live": live, "was": before})
    return success({"shop_live": live}, "The shop is live" if live else "The shop is offline — only admins can see it")


@admin_router.get("/settings")
async def admin_get_settings(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCatalogService(db).get_settings())


@admin_router.put("/settings")
async def admin_update_settings(payload: ShopSettingsUpdate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCatalogService(db).update_settings(payload)
    await _audit(db, current_user, "SHOP_UPDATE_SETTINGS", "shop_settings", "main", {"fields": sorted(payload.model_dump(exclude_unset=True))})
    return success(out, "Shop settings saved")


@admin_router.get("/home-banners")
async def admin_home_banners(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopBundleService(db).admin_list_banners())


@admin_router.post("/home-banners")
async def admin_create_home_banner(payload: HomeBannerCreate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopBundleService(db).create_banner(payload)
    await _audit(db, current_user, "SHOP_CREATE_HOME_BANNER", "shop_home_banners", out["id"])
    return success(out, "Banner added")


@admin_router.put("/home-banners/{banner_id}")
async def admin_update_home_banner(banner_id: str, payload: HomeBannerUpdate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopBundleService(db).update_banner(banner_id, payload)
    await _audit(db, current_user, "SHOP_UPDATE_HOME_BANNER", "shop_home_banners", banner_id, {"fields": sorted(payload.model_dump(exclude_unset=True))})
    return success(out, "Banner updated")


@admin_router.delete("/home-banners/{banner_id}")
async def admin_delete_home_banner(banner_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopBundleService(db).delete_banner(banner_id)
    await _audit(db, current_user, "SHOP_DELETE_HOME_BANNER", "shop_home_banners", banner_id)
    return success(None, "Banner deleted")


@admin_router.get("/collections")
async def admin_collections(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopBundleService(db).admin_list_collections())


@admin_router.post("/collections")
async def admin_create_collection(payload: CollectionCreate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopBundleService(db).create_collection(payload)
    await _audit(db, current_user, "SHOP_CREATE_COLLECTION", "shop_collections", out["id"], {"title": out["title"]})
    return success(out, "Group added")


@admin_router.put("/collections/{collection_id}")
async def admin_update_collection(collection_id: str, payload: CollectionUpdate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopBundleService(db).update_collection(collection_id, payload)
    await _audit(db, current_user, "SHOP_UPDATE_COLLECTION", "shop_collections", collection_id, {"fields": sorted(payload.model_dump(exclude_unset=True))})
    return success(out, "Group updated")


@admin_router.delete("/collections/{collection_id}")
async def admin_delete_collection(collection_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopBundleService(db).delete_collection(collection_id)
    await _audit(db, current_user, "SHOP_DELETE_COLLECTION", "shop_collections", collection_id)
    return success(None, "Group deleted")


@admin_router.get("/combos")
async def admin_combos(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopBundleService(db).admin_list_combos())


@admin_router.post("/combos")
async def admin_create_combo(payload: ComboCreate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopBundleService(db).create_combo(payload)
    await _audit(db, current_user, "SHOP_CREATE_COMBO", "shop_combos", out["id"], {"title": out["title"], "price": out["price"]})
    return success(out, "Combo added")


@admin_router.put("/combos/{combo_id}")
async def admin_update_combo(combo_id: str, payload: ComboUpdate, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopBundleService(db).update_combo(combo_id, payload)
    await _audit(db, current_user, "SHOP_UPDATE_COMBO", "shop_combos", combo_id, {"fields": sorted(payload.model_dump(exclude_unset=True))})
    return success(out, "Combo updated")


@admin_router.delete("/combos/{combo_id}")
async def admin_delete_combo(combo_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopBundleService(db).delete_combo(combo_id)
    await _audit(db, current_user, "SHOP_DELETE_COMBO", "shop_combos", combo_id)
    return success(None, "Combo deleted")


@shop_section_router.get("/orders", dependencies=[Depends(allow_section("shop_orders", "view"))])
async def admin_orders(
    status: str = Query("", pattern="^(|pending_payment|confirmed|packed|shipped|delivered|cancelled|returned|needs_attention|help)$"),
    q: str = Query("", max_length=60),
    page: int = Query(1, ge=1, le=1000),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    rows, total = await ShopOrderService(db).admin_list(status, q, page, page_size)
    return paginated(rows, page, page_size, total)


@shop_section_router.get("/orders/export", dependencies=[Depends(allow_section("shop_orders", "view"))])
async def admin_export_orders(
    status: str = Query("", pattern="^(|pending_payment|confirmed|packed|shipped|delivered|cancelled|returned|needs_attention|help)$"),
    q: str = Query("", max_length=60),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    from datetime import date
    return _csv(await ShopOrderService(db).export_rows(status, q), f"blussit-orders-{date.today()}.csv", ["Order", "Status"])


@shop_section_router.post("/orders/{order_id}/note", dependencies=[Depends(allow_section("shop_orders", "edit"))])
async def admin_order_note(order_id: str, payload: OrderNote, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopOrderService(db).add_note(order_id, payload.note, current_user.email or current_user.id)
    await _audit(db, current_user, "SHOP_ORDER_NOTE", "shop_orders", order_id)
    return success(out, "Note added")


@shop_section_router.get("/orders/{order_id}", dependencies=[Depends(allow_section("shop_orders", "view"))])
async def admin_order(order_id: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopOrderService(db).admin_get(order_id))


@shop_section_router.post("/orders/{order_id}/status", dependencies=[Depends(allow_section("shop_orders", "edit"))])
async def admin_order_status(order_id: str, payload: OrderStatusChange, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopOrderService(db).set_status(order_id, payload, current_user.id)
    await _audit(db, current_user, "SHOP_ORDER_STATUS", "shop_orders", order_id, {"status": payload.status})
    return success(out, "Order updated")


@shop_section_router.put("/orders/{order_id}/shipment", dependencies=[Depends(allow_section("shop_orders", "edit"))])
async def admin_order_shipment(order_id: str, payload: ShipmentInfo, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopOrderService(db).update_shipment(order_id, payload)
    await _audit(db, current_user, "SHOP_ORDER_SHIPMENT", "shop_orders", order_id)
    return success(out, "Delivery details saved")


@shop_section_router.post("/orders/{order_id}/help/{help_id}/reply", dependencies=[Depends(allow_section("shop_orders", "edit"))])
async def admin_order_help_reply(order_id: str, help_id: str, payload: OrderHelpReply, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopOrderService(db).answer_help(order_id, help_id, payload)
    await _audit(db, current_user, "SHOP_ORDER_HELP_REPLY", "shop_orders", order_id)
    return success(out, "Reply sent")


@shop_section_router.post("/orders/{order_id}/cancel", dependencies=[Depends(allow_section("shop_orders", "edit"))])
async def admin_cancel_order(order_id: str, payload: OrderCancel, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    svc = ShopOrderService(db)
    await svc.cancel(order_id, payload.reason, actor="admin", is_admin=current_user.role == "admin", actor_id=current_user.id, fee=payload.cancellation_fee)
    after = await svc.admin_get(order_id)
    await _audit(db, current_user, "SHOP_ORDER_CANCEL", "shop_orders", order_id, {"reason": payload.reason, "cancellation_fee": after.get("cancellation_fee"), "refund_amount": after.get("refund_amount")})
    return success(after, "Order cancelled")


@shop_section_router.post("/orders/{order_id}/return-stock", dependencies=[Depends(allow_section("shop_orders", "edit"))])
async def admin_return_stock(order_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    svc = ShopOrderService(db)
    await svc.return_stock(order_id, current_user.id)
    await _audit(db, current_user, "SHOP_ORDER_RETURN_STOCK", "shop_orders", order_id)
    return success(await svc.admin_get(order_id), "Stock returned")


@shop_section_router.post("/orders/{order_id}/refund", dependencies=[Depends(allow_section("shop_orders", "edit"))])
async def admin_refund_order(order_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopOrderService(db).refund_order(order_id)
    await _audit(db, current_user, "SHOP_ORDER_REFUND", "shop_orders", order_id)
    return success(out, "Refund requested")


@shop_section_router.get("/sales", dependencies=[Depends(allow_section("shop_orders", "view"))])
async def admin_sales(days: int = Query(30, ge=1, le=365), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopOrderService(db).sales(days))


@shop_section_router.get("/orders/{order_id}/invoice", dependencies=[Depends(allow_section("shop_orders", "view"))])
async def admin_invoice(order_id: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    pdf, name = await ShopInvoiceService(db).pdf_for(order_id)
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store"})


# ───────────── courier (Delhivery) ─────────────
@admin_router.get("/courier")
async def courier_summary(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCourierService(db).summary())


@admin_router.post("/courier/refresh")
async def courier_refresh_all(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCourierService(db).refresh_all(), "Courier status refreshed")


@admin_router.post("/courier/pickup")
async def courier_pickup(payload: PickupRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    out = await ShopCourierService(db).pickup(payload)
    await _audit(db, current_user, "SHOP_COURIER_PICKUP", "shop_settings", "main", out)
    return success(out, "Pickup requested")


@admin_router.get("/orders/{order_id}/courier/parcel")
async def courier_parcel(order_id: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    service = ShopCourierService(db)
    return success(await service.parcel(await service._order(order_id)))


@admin_router.post("/orders/{order_id}/courier/book")
async def courier_book(order_id: str, payload: CourierParcel, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopCourierService(db).book(order_id, payload)
    await _audit(db, current_user, "SHOP_COURIER_BOOK", "shop_orders", order_id)
    return success(await ShopOrderService(db).admin_get(order_id))


@admin_router.post("/orders/{order_id}/courier/refresh")
async def courier_refresh(order_id: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopCourierService(db).refresh(order_id)
    return success(await ShopOrderService(db).admin_get(order_id))


@admin_router.post("/orders/{order_id}/courier/cancel")
async def courier_cancel(order_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ShopCourierService(db).cancel_by_admin(order_id)
    await _audit(db, current_user, "SHOP_COURIER_CANCEL", "shop_orders", order_id)
    return success(await ShopOrderService(db).admin_get(order_id))


@admin_router.get("/orders/{order_id}/courier/label")
async def courier_label(order_id: str, size: str = Query("4x6", pattern="^(4x6|a4)$"), db: AsyncIOMotorDatabase = Depends(get_db)):
    pdf, name = await ShopCourierService(db).label_pdf(order_id, size)
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{name}"', "Cache-Control": "private, no-store"})


@admin_router.get("/orders/{order_id}/courier/label/delhivery")
async def courier_label_delhivery(order_id: str, db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await ShopCourierService(db).label(order_id))
