"""
Fill the LOCAL test database with a sample shop: categories, 12 products, a group, a combo and an offer.

    cd backend && .venv/bin/python -m app.scripts.seed_shop_dev

Refuses to run unless settings.dev_tools_active (local database only), so it can never touch production.
Idempotent (skips anything whose name already exists). The real catalogue is entered by the admin in Admin > Shop.
"""
import asyncio
import sys

from app.core.config import settings

CATEGORIES = ["Wash And Shampoo", "Polish And Protect", "Interior Care", "Tyre And Wheel", "Accessories"]
# name, size, price, mrp, category, short line, description
PRODUCTS = [
    ("Quick Detailer Spray", "500 ml", 399, 499, "Polish And Protect", "Spray and wipe for a deep gloss.", "A spray-and-wipe finish that lifts light dust and leaves a clean, deep gloss between washes."),
    ("Car Polish", "500 ml", 449, 549, "Polish And Protect", "Restores shine to dull paint.", "A smooth polish that brings back depth and shine to dull paintwork."),
    ("Scratch Remover", "250 ml", 349, 449, "Polish And Protect", "Softens light scratches and swirls.", "Fine compound that softens light surface scratches and swirl marks."),
    ("Foam Car Shampoo", "1 L", 349, 449, "Wash And Shampoo", "Thick foam, rinses clean.", "Rich foam that lifts dirt gently without stripping wax or sealant."),
    ("Streak Free Glass Cleaner", "500 ml", 199, None, "Wash And Shampoo", "Clear glass, no streaks.", "Clears road film and fingerprints from windows and mirrors without streaks."),
    ("Microfibre Towel Set", "Pack Of 3", 299, 399, "Accessories", "Soft, lint-free towels.", "Plush, lint-free towels for drying, buffing and wiping down."),
    ("Foam Applicator Pads", "Pack Of 4", 149, None, "Accessories", "Even polish and wax application.", "Soft foam pads for even polish, wax and dressing application."),
    ("Tyre And Trim Shine", "250 ml", 249, None, "Tyre And Wheel", "A deep black finish.", "A rich black finish for tyres and plastic trim that lasts between washes."),
    ("Wheel And Rim Cleaner", "500 ml", 329, 399, "Tyre And Wheel", "Cuts brake dust.", "Breaks down brake dust and road grime on alloys and steel rims."),
    ("Dashboard Polish", "250 ml", 279, None, "Interior Care", "A clean, non-greasy shine.", "A clean, non-greasy shine for dashboards and door panels."),
    ("Interior Cleaner", "500 ml", 349, None, "Interior Care", "Seats, mats and plastics.", "Lifts marks and stains from seats, mats and plastics."),
    ("Leather Conditioner", "250 ml", 429, 529, "Interior Care", "Keeps leather soft.", "Keeps leather seats soft and protected from cracking."),
]


async def seed_shop() -> None:
    from app.core.database import close_mongo_connection, connect_to_mongo, mongodb
    from app.schemas.shop_schema import CollectionCreate, ComboCreate, ComboItem, OfferCreate, ProductCreate, ShopCategoryCreate, ShopSettingsUpdate
    from app.services.shop_bundle_service import ShopBundleService
    from app.services.shop_catalog_service import ShopCatalogService

    await connect_to_mongo()
    db = mongodb.db
    try:
        cat, bun = ShopCatalogService(db), ShopBundleService(db)
        admin = await db.users.find_one({"role": "admin"})
        actor = str(admin["_id"]) if admin else "seed"
        cat_ids: dict[str, str] = {}
        for i, name in enumerate(CATEGORIES):
            row = await db.shop_categories.find_one({"name": name, "is_deleted": {"$ne": True}})
            cat_ids[name] = str(row["_id"]) if row else (await cat.create_category(ShopCategoryCreate(name=name, display_order=i)))["id"]
        ids: dict[str, str] = {}
        for i, (name, size, price, mrp, category, short, desc) in enumerate(PRODUCTS):
            row = await db.shop_products.find_one({"name": name, "is_deleted": {"$ne": True}})
            if row:
                ids[name] = str(row["_id"])
                continue
            made = await cat.create_product(ProductCreate(name=name, size_label=size, price=price, mrp=mrp, category_id=cat_ids[category], short_description=short, description=desc, stock_qty=25, is_featured=i < 3, display_order=i, weight_grams=600), actor)
            ids[name] = made["id"]
        if not await db.shop_collections.find_one({"title": "Wash Day Essentials", "is_deleted": {"$ne": True}}):
            await bun.create_collection(CollectionCreate(title="Wash Day Essentials", description="Everything for a proper wash at home.", product_ids=[ids["Foam Car Shampoo"], ids["Microfibre Towel Set"], ids["Streak Free Glass Cleaner"], ids["Foam Applicator Pads"]], show_on_home=True))
        if not await db.shop_combos.find_one({"title": "Shine Kit", "is_deleted": {"$ne": True}}):
            await bun.create_combo(ComboCreate(title="Shine Kit", description="Polish, detailer and a towel set.", items=[ComboItem(product_id=ids["Car Polish"], qty=1), ComboItem(product_id=ids["Quick Detailer Spray"], qty=1), ComboItem(product_id=ids["Microfibre Towel Set"], qty=1)], price=999))
        if not await db.shop_offers.find_one({"title": "Launch Offer", "is_deleted": {"$ne": True}}):
            await cat.create_offer(OfferCreate(title="Launch Offer", badge_text="10% Off", kind="percent", value=10, scope="product", target_ids=[ids["Car Polish"], ids["Foam Car Shampoo"]]))
        await cat.update_settings(ShopSettingsUpdate(cod_enabled=True, cod_fee=30, shipping_fee=50, free_shipping_above=499, legal_name="Blussit", address="Indore, Madhya Pradesh", phone="9999900000"))
        print(f"Sample shop ready: {len(PRODUCTS)} products, 1 group, 1 combo, 1 offer, COD on (fee Rs 30), shipping Rs 50 (free above Rs 499).")
    finally:
        await close_mongo_connection()


if __name__ == "__main__":
    if not settings.dev_tools_active:
        sys.exit(
            "Refusing to seed: this only runs against the LOCAL test database "
            f"(APP_ENV={settings.APP_ENV}, database local={settings.mongo_is_local}, DEV_TOOLS_ENABLED={settings.DEV_TOOLS_ENABLED})."
        )
    asyncio.run(seed_shop())
