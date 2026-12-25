"""
Seeds the database with a super admin account, service categories &
services, a sample service center, subscription plans, and landing-page
content (FAQs, testimonials) so the app is demo-ready immediately.

Run with:  python -m app.seed

SAFETY (founder rule, 2026-12-20: a deploy/seed never overwrites the business's data): this is a LOCAL development
tool. On a local database a re-run refreshes the demo catalogue. On any other database it refuses to run unless that
database holds no catalogue yet (a brand-new empty environment) — it never touches a database that already has
services, coupons, plans, FAQs or centers, because those are edited by the admin and live in the database.
Nothing imports this module at runtime and no deploy script calls it.
"""
import asyncio
import os
import secrets
from pathlib import Path
from datetime import datetime, timedelta, timezone

from bson import ObjectId

from app.core.cache_namespaces import bump_catalogue, bump_centers, bump_settings
from app.core.config import settings
from app.core.database import close_mongo_connection, connect_to_mongo, mongodb
from app.core.security import hash_password
from app.utils.text import slugify


# Demo staff logins (admin / center manager / captain). No password literal
# lives in this public repo. Staff accounts are created only when the target
# database is on this machine (settings.mongo_is_local) — never on
# Atlas/production. The password for each role comes from, in order:
#   1. env SEED_ADMIN_PASSWORD / SEED_MANAGER_PASSWORD / SEED_CAPTAIN_PASSWORD
#   2. the git-ignored file backend/.seed-credentials.local (KEY=value lines)
#   3. a newly generated random password, written to that file (mode 600).
# Only the file path is ever printed, never a password.
CREDENTIALS_FILE = Path(__file__).resolve().parent.parent / ".seed-credentials.local"
_CRED_HEADER = "# Local dev seed passwords (git-ignored, generated). Delete a line to regenerate it.\n"


def _read_credentials() -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        for line in CREDENTIALS_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, val = line.partition("=")
                values[key.strip()] = val.strip()
    except OSError:
        pass
    return values


def _generate_password() -> str:
    # 20 url-safe chars + a fixed suffix so it satisfies the complexity rule
    # (upper, lower, digit, symbol) whatever the random part contained.
    return secrets.token_urlsafe(15) + "aA1!"


def _staff_password(role: str) -> str:
    key = f"SEED_{role.upper()}_PASSWORD"
    from_env = os.environ.get(key)
    if from_env:
        return from_env
    stored = _read_credentials()
    if stored.get(key):
        return stored[key]
    stored[key] = _generate_password()
    body = _CRED_HEADER + "".join(f"{k}={v}\n" for k, v in stored.items())
    fd = os.open(CREDENTIALS_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(body)
    os.chmod(CREDENTIALS_FILE, 0o600)
    print(f"Generated a password for the {role} seed account -> see {CREDENTIALS_FILE}")
    return stored[key]


async def seed() -> None:
    await connect_to_mongo()
    db = mongodb.db

    print("Seeding database:", settings.MONGO_DB_NAME)
    if not settings.mongo_is_local:
        # Business data lives in the database; a seed must never refresh/overwrite it. Only an EMPTY environment
        # (first launch of a new cloud) may be seeded, and then everything below is a plain insert.
        for name in ("services", "combo_offers", "coupons", "subscription_plans", "faqs", "service_centers", "vehicle_types", "categories"):
            if await db[name].count_documents({}, limit=1):
                await close_mongo_connection()
                raise SystemExit(
                    f"Refusing to seed: this is not a local database and it already has data in '{name}'. "
                    "Seeding is for local development or a brand-new empty database only."
                )
    staff_allowed = settings.mongo_is_local
    if not staff_allowed:
        print("Not a local database: demo staff accounts are NOT created (catalogue data only).")

    # --- Super Admin -------------------------------------------------
    admin_email = "admin@doorstepvehiclecare.in"
    existing_admin = await db.users.find_one({"email": admin_email})
    if not existing_admin and staff_allowed:
        await db.users.insert_one(
            {
                "full_name": "Platform Super Admin",
                "email": admin_email,
                "phone": "9999999999",
                "password_hash": hash_password(_staff_password("admin")),
                "role": "admin",
                "status": "active",
                "is_deleted": False,
                "created_at": datetime.now(timezone.utc),
            }
        )
        print(f"Created super admin -> {admin_email} (password: see {CREDENTIALS_FILE.name})")
    elif existing_admin:
        print("Super admin already exists, skipping.")

    # --- Vehicle Types -------------------------------------------------
    # Admin-managed, not a fixed enum (see app/models/vehicle_type.py) — seed
    # a starting set so services/plans below have real ids to reference.
    vehicle_type_seeds = [
        ("Hatchback", "hatchback"), ("Sedan", "sedan"), ("SUV", "suv"),
        ("XUV 5-Seater", "xuv-5-seater"), ("XUV 7-Seater", "xuv-7-seater"), ("Bike", "bike"),
    ]
    vehicle_type_ids: dict[str, str] = {}
    for i, (name, slug) in enumerate(vehicle_type_seeds):
        existing = await db.vehicle_types.find_one({"slug": slug})
        if existing:
            vehicle_type_ids[slug] = str(existing["_id"])
            continue
        result = await db.vehicle_types.insert_one({"name": name, "slug": slug, "display_order": i, "is_active": True, "is_deleted": False})
        vehicle_type_ids[slug] = str(result.inserted_id)
    # "car" as shorthand for "every car-shaped type" (used below to keep the
    # service/plan definitions readable instead of spelling out all 5 ids
    # every time).
    car_type_ids = [vehicle_type_ids[s] for s in ("hatchback", "sedan", "suv", "xuv-5-seater", "xuv-7-seater")]
    print("Vehicle types ready:", vehicle_type_ids)

    # --- Categories & Services ----------------------------------------
    categories = [
        {"name": "Car Care", "slug": "car-care", "description": "Complete exterior & interior care for cars and SUVs.", "display_order": 1},
        {"name": "Bike Care", "slug": "bike-care", "description": "Doorstep wash and cleaning for two-wheelers.", "display_order": 2},
        {"name": "Premium Detailing", "slug": "premium-detailing", "description": "Subscription-based premium plans.", "display_order": 3},
    ]
    category_ids = {}
    for cat in categories:
        existing = await db.categories.find_one({"slug": cat["slug"]})
        if existing:
            category_ids[cat["slug"]] = str(existing["_id"])
            continue
        cat.update({"icon": None, "is_active": True, "is_deleted": False})
        result = await db.categories.insert_one(cat)
        category_ids[cat["slug"]] = str(result.inserted_id)
    print("Categories ready:", category_ids)

    # --- Services -----------------------------------------------------
    # The launch catalogue. Car prices step up ₹10 per vehicle type
    # (hatchback → sedan → SUV → XUV 5-seater → XUV 7-seater) on both the
    # selling price and the struck-through "actual" (original) price. Bike
    # Wash is one product sold as 1–4 bike variants (variant_group); the two
    # add-ons are optional extras offered on top of a main service.
    # Re-running the seed refreshes catalogue fields on existing services
    # (matched by slug) but leaves image / captain_fee / is_active alone.
    bike_id = vehicle_type_ids["bike"]

    def stepped(base: float) -> dict[str, float]:
        return {vt_id: float(base + 10 * i) for i, vt_id in enumerate(car_type_ids)}

    def car(name, price, original, minutes, includes, *, order, featured=True, addon=False, flat=False, offer=None):
        return {
            "category": "car-care", "name": name, "vehicle_types": car_type_ids,
            "price": float(price), "original_price": float(original) if original else None,
            # Add-ons are a flat charge; main services carry the ₹10 steps
            # unless `flat` (one offer price for every car type).
            "vehicle_type_prices": {} if addon else ({vt_id: float(price) for vt_id in car_type_ids} if flat else stepped(price)),
            "vehicle_type_original_prices": stepped(original) if original and not addon else {},
            "duration_minutes": minutes, "description": "\n".join(includes),
            "is_featured": featured, "is_addon": addon, "variant_group": None, "variant_label": None,
            "display_order": order,
            # An offer service is prepaid, pays the distance charge, and
            # carries the tag the landing popup promotes — and no first-time
            # price may undercut the offer price.
            "prepaid_only": bool(offer), "charges_travel": bool(offer), "offer_tag": offer,
            **({"discounted_price": None, "vehicle_type_discounted_prices": {}} if offer else {}),
        }

    def bike(name, price, minutes, includes, *, order, label=None, featured=False, addon=False):
        return {
            "category": "bike-care", "name": name, "vehicle_types": [bike_id],
            "price": float(price), "original_price": None,
            "vehicle_type_prices": {}, "vehicle_type_original_prices": {},
            "duration_minutes": minutes, "description": "\n".join(includes),
            "is_featured": featured, "is_addon": addon,
            "variant_group": None if addon else "bike-wash", "variant_label": label,
            "display_order": order,
            "prepaid_only": False, "charges_travel": False, "offer_tag": None,
        }

    star_wash_includes = ["Exterior foam wash", "Interior vacuum", "Dashboard polish"]
    services = [
        car("Waterless Service", 319, 399, 45, ["Waterless exterior clean", "Interior vacuum", "Dashboard polish"], order=1),
        car("Star Wash", 349, 449, 45, star_wash_includes, order=2),
        car("Deep Cleaning", 699, 999, 90, ["Foam wash, vacuum & dashboard polish", "Seat cleaning", "Floor & mats cleaning", "Pedal & door (gate) cleaning"], order=3),
        # ₹149 launch offer for every car type, struck against the old MRP.
        car("Jet Wash", 149, 299, 30, ["Exterior foam wash", "Tyre polish"], order=4, flat=True, offer="Special offer"),
        # Standalone bike wash: ₹99 for one bike or the ₹159 two-bike combo.
        # Each is its own variant so both prices stay editable in Admin →
        # Services; more counts can be added there with the same variant group.
        bike("Bike Wash", 99, 20, ["Bike foam wash"], order=5, label="1 bike", featured=True),
        bike("Bike Wash (2 bikes)", 159, 35, ["Bike foam wash for 2 bikes"], order=6, label="2 bikes"),
        # Add-ons: offered in the wizard once a main service is selected.
        car("Exterior Polish", 200, None, 20, ["Normal exterior body polish"], order=10, featured=False, addon=True),
        car("Extra Bike Wash", 60, None, 20, ["Foam wash for one bike, added to your car wash"], order=11, featured=False, addon=True),
        bike("Bike Polish", 30, 10, ["Bike body polish"], order=12, addon=True),
    ]
    service_ids: dict[str, str] = {}
    for svc in services:
        slug = slugify(svc["name"])
        catalogue = {k: v for k, v in svc.items() if k != "category"}
        catalogue["category_id"] = category_ids[svc["category"]]
        catalogue["slug"] = slug
        existing = await db.services.find_one({"slug": slug})
        if existing:
            await db.services.update_one({"_id": existing["_id"]}, {"$set": catalogue})
            service_ids[slug] = str(existing["_id"])
            continue
        catalogue.update({"discounted_price": None, "vehicle_type_discounted_prices": {}, "image": None, "is_active": True, "is_deleted": False})
        result = await db.services.insert_one(catalogue)
        service_ids[slug] = str(result.inserted_id)

    # Retire the pre-launch demo services (kept, not deleted, so old bookings
    # still resolve their names).
    legacy_slugs = [
        "exterior-wash", "foam-wash", "interior-cleaning", "vacuum-cleaning", "wax-polish", "dashboard-polish",
        "bike-foam-wash", "bike-water-wash", "chain-cleaning",
        # 3–5 bike variants were dropped in favour of the two-bike combo only.
        "bike-wash-3-bikes", "bike-wash-4-bikes", "bike-wash-5-bikes",
    ]
    retired = await db.services.update_many({"slug": {"$in": legacy_slugs}, "is_active": True}, {"$set": {"is_active": False}})
    print(f"Services seeded ({len(services)} in catalogue, {retired.modified_count} legacy retired).")

    # --- Launch offer coupon ----------------------------------------------
    # A real admin-managed offer row, not a hidden code path. Admins can
    # turn it off from Coupons, extend dates, or create the same style of
    # "free add-on with selected service" offer later.
    ist = timezone(timedelta(hours=5, minutes=30))
    await db.coupons.update_one(
        {"code": "FREEBIKE"},
        {
            "$set": {
                "code": "FREEBIKE",
                "description": "Launch offer: free bike wash with Star Wash or Deep Cleaning.",
                "coupon_type": "flat",
                "value": 0.0,
                "min_order_value": 0.0,
                "max_discount_amount": None,
                "usage_limit_per_user": 1,
                "total_usage_limit": None,
                "valid_from": datetime(2026, 9, 1, 0, 0, 0, tzinfo=ist),
                "valid_until": datetime(2026, 9, 27, 23, 59, 59, tzinfo=ist),
                # Discontinued 2026-09-27 (replaced by the Jet Wash ₹149 offer) —
                # a re-seed must never switch it back on.
                "is_active": False,
                "offer_kind": "free_addon_with_service",
                "eligible_service_keywords": ["star", "deep cleaning"],
                "free_addon_keywords": ["extra bike wash"],
                "is_deleted": False,
            },
            "$setOnInsert": {"total_used": 0},
        },
        upsert=True,
    )
    print("Launch offer coupon ready: FREEBIKE")

    # --- Service Center -------------------------------------------------
    existing_center = await db.service_centers.find_one({"code": "IND-0001"})
    if not existing_center:
        result = await db.service_centers.insert_one(
            {
                "name": "Indore Central Service Hub",
                "code": "IND-0001",
                "location": {
                    "address": "Star building, 129, Lay Park Colony, Shivampuri Colony, Indore",
                    "city": "Indore",
                    "state": "Madhya Pradesh",
                    "pincode": "452001",
                    "latitude": 22.68328,
                    "longitude": 75.866354,
                    "service_pincodes": ["452001", "452002", "452003", "452010"],
                    "radius_km": 6.0,
                },
                "manager_id": None,
                "contact_phone": "9999900000",
                "contact_email": "indore@doorstepvehiclecare.in",
                # The real opening hours, 7:00 AM – 7:00 PM (founder,
                # 2026-10-07) — only for a NEW seeded center; an existing
                # center's stored hours are never touched here.
                "working_hours_start": "07:00",
                "working_hours_end": "19:00",
                # 3-hour admin slots (07-10, 10-13, 13-16, 16-19), 50/day
                # split evenly across them by default — see
                # app/utils/slots.py / BookingService._reserve_slot_capacity.
                "slot_duration_minutes": 180,
                "default_slot_capacity": 13,
                "max_bookings_per_day": 50,
                "is_active": True,
                "is_deleted": False,
            }
        )
        center_id = str(result.inserted_id)

    if not existing_center and not staff_allowed:
        print("Created service center (no demo manager/captain — not a local database).")
    elif not existing_center:
        manager_email = "manager.indore@doorstepvehiclecare.in"
        manager_result = await db.users.insert_one(
            {
                "full_name": "Indore Hub Manager",
                "email": manager_email,
                "phone": "9999911111",
                "password_hash": hash_password(_staff_password("manager")),
                "role": "manager",
                "status": "active",
                "service_center_id": center_id,
                "is_deleted": False,
                "created_at": datetime.now(timezone.utc),
            }
        )
        await db.service_centers.update_one({"_id": result.inserted_id}, {"$set": {"manager_id": str(manager_result.inserted_id)}})
        print(f"Created service center + manager -> {manager_email} (password: see {CREDENTIALS_FILE.name})")

        captain_email = "captain.indore@doorstepvehiclecare.in"
        captain_result = await db.users.insert_one(
            {
                "full_name": "Rahul Verma",
                "email": captain_email,
                "phone": "9999922222",
                "password_hash": hash_password(_staff_password("captain")),
                "role": "captain",
                "status": "active",
                "service_center_id": center_id,
                "is_deleted": False,
                "created_at": datetime.now(timezone.utc),
            }
        )
        captain_id = str(captain_result.inserted_id)
        await db.captain_wallets.insert_one(
            {"captain_id": captain_id, "balance": 200.0, "minimum_balance": 50.0, "is_deleted": False}
        )
        print(f"Created captain -> {captain_email} (password: see {CREDENTIALS_FILE.name}; wallet seeded with ₹200)")

    # --- Pricing configuration --------------------------------------------
    existing_pricing = await db.settings.find_one({"key": "pricing_config"})
    if not existing_pricing:
        await db.settings.insert_one(
            {
                "key": "pricing_config",
                "value": {"per_km_rate": 5.0, "default_captain_service_fee": 40.0, "customer_free_km": 5.0, "customer_per_km_rate": 2.0},
                "description": "Captain payout + customer distance charge configuration",
                "is_deleted": False,
            }
        )
        await bump_settings()
        print("Pricing configuration seeded (₹5/km + ₹40 default captain fee).")

    # --- Subscription Plans ----------------------------------------------
    # Monthly -> Quarterly -> Yearly is a natural upgrade ladder — wired up
    # via upgrade_to_plan_ids below once all three exist, to demo the
    # admin-controlled-upgrade-path feature out of the box.
    #
    # Each plan names EXACTLY which service(s) it covers via
    # included_service_ids — "fixed type of service, decided by admin, not
    # the customer at booking time" (see BookingService._subscription_discount
    # for what happens if a customer books something else on it: a same-visit
    # "swap", charged the price difference, never free-for-anything).
    star_wash_id = service_ids.get("star-wash")
    # Plans created before the launch catalogue pointed at the retired Foam
    # Wash — move them onto Star Wash so subscriptions keep working.
    legacy_foam = await db.services.find_one({"slug": "foam-wash"})
    if legacy_foam and star_wash_id:
        await db.subscription_plans.update_many({"included_service_ids": str(legacy_foam["_id"])}, {"$set": {"included_service_ids.$": star_wash_id}})
    plans = [
        {"name": "Monthly Shine", "billing_cycle": "monthly", "price": 799, "total_service_count": 4},
        {"name": "Quarterly Shine", "billing_cycle": "quarterly", "price": 2199, "total_service_count": 12},
        {"name": "Yearly Shine", "billing_cycle": "yearly", "price": 7999, "total_service_count": 48},
    ]
    plan_ids: dict[str, str] = {}
    for plan in plans:
        slug = plan["name"].lower().replace(" ", "-")
        existing = await db.subscription_plans.find_one({"slug": slug})
        if existing:
            plan_ids[plan["name"]] = str(existing["_id"])
            continue
        doc = {
            "name": plan["name"],
            "slug": slug,
            "description": f"{plan['total_service_count']}x Star Wash at your doorstep.",
            "billing_cycle": plan["billing_cycle"],
            "price": plan["price"],
            "discounted_price": None,
            "vehicle_type_prices": {},
            "vehicle_type_discounted_prices": {},
            "included_service_ids": [star_wash_id] if star_wash_id else [],
            "total_service_count": plan["total_service_count"],
            "vehicle_types": [],  # unrestricted — every vehicle type eligible
            "upgrade_to_plan_ids": [],
            "is_active": True,
            "is_popular": plan["name"] == "Quarterly Shine",
            "display_order": 0,
            "is_deleted": False,
        }
        # Demo of admin-set per-vehicle-type pricing (Monthly Shine only —
        # the other two keep a flat price so both cases are visible):
        # same plan, different cost by vehicle type, no fixed spread.
        if plan["name"] == "Monthly Shine":
            by_slug = {"hatchback": 399.0, "sedan": 449.0, "suv": 499.0, "xuv-5-seater": 549.0, "xuv-7-seater": 699.0}
            doc["vehicle_type_prices"] = {vehicle_type_ids[slug]: price for slug, price in by_slug.items() if slug in vehicle_type_ids}
        result = await db.subscription_plans.insert_one(doc)
        plan_ids[plan["name"]] = str(result.inserted_id)

    if "Monthly Shine" in plan_ids and "Quarterly Shine" in plan_ids:
        await db.subscription_plans.update_one({"_id": ObjectId(plan_ids["Monthly Shine"])}, {"$set": {"upgrade_to_plan_ids": [plan_ids["Quarterly Shine"]]}})
    if "Quarterly Shine" in plan_ids and "Yearly Shine" in plan_ids:
        await db.subscription_plans.update_one({"_id": ObjectId(plan_ids["Quarterly Shine"])}, {"$set": {"upgrade_to_plan_ids": [plan_ids["Yearly Shine"]]}})
    print("Subscription plans seeded.")

    # --- FAQs -------------------------------------------------------------
    faqs = [
        ("How does doorstep vehicle cleaning work?", "Book a service, and our verified captain arrives at your location with all equipment to clean your vehicle on the spot."),
        ("Is my vehicle safe with your captains?", "All captains are background-verified and trained professionals who follow strict quality and safety checklists."),
        ("What if I need to cancel or reschedule?", "You can cancel or reschedule any booking up to the point a captain starts the service, directly from your dashboard."),
        ("Do you offer subscription plans?", "Yes — monthly, quarterly, and yearly plans are available with a fixed number of included services."),
    ]
    for i, (q, a) in enumerate(faqs):
        existing = await db.faqs.find_one({"question": q})
        if existing:
            continue
        await db.faqs.insert_one({"question": q, "answer": a, "display_order": i, "is_active": True, "is_deleted": False})
    print("FAQs seeded.")

    # Boot-time writes above went straight to vehicle_types/categories/services/service_centers
    # (no repository, so no hook) — bump once, here, rather than at each call site.
    await bump_catalogue()
    await bump_centers()

    print("\nSeeding complete.")
    await close_mongo_connection()


if __name__ == "__main__":
    asyncio.run(seed())
