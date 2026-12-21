"""
Seed a LOCAL load-test database and write the fixture file the locustfile
reads (scripts/loadtest/README.md). Run with the backend's venv, from the
repository root, with every setting passed explicitly (never `source` an
env file):

    ENV_FILE=/dev/null PYTHONPATH=backend \
    MONGO_URI="mongodb://127.0.0.1:27099/?replicaSet=rs0&directConnection=true" \
    MONGO_DB_NAME=loadtest_local JWT_SECRET_KEY=<the backend's> \
    backend/.venv/bin/python scripts/loadtest/seed_local.py /tmp/loadtest-fixture.json

Refuses anything but a database on this machine whose name starts with
`loadtest_` or `feat_scale_`. Builds every index (like the worker does),
runs the normal seed (catalogue, a center, staff), then adds one verified
customer with a vehicle + address, a few Contact Card rows, and writes
{token, customer_id, address_id, vehicle_type, service_id, card_ids,
 active_card_ids, dial_codes} to the output path. Half the cards are live
(owned by the seeded customer, alerts + calls on) so the scan scenario
measures a real scan.
"""
import asyncio
import json
import sys
from datetime import datetime, timezone

from app.core.config import settings
from app.core.database import connect_to_mongo, mongodb
from app.core.security import create_access_token, hash_password

ALLOWED_PREFIXES = ("loadtest_", "feat_scale_")


def _refuse_unless_local() -> None:
    if not settings.mongo_is_local:
        sys.exit("Refusing: MONGO_URI is not a database on this machine (load tests are local / staging only).")
    if not settings.MONGO_DB_NAME.startswith(ALLOWED_PREFIXES):
        sys.exit(f"Refusing: MONGO_DB_NAME must start with one of {ALLOWED_PREFIXES} (a throwaway database).")


async def main(out_path: str) -> None:
    _refuse_unless_local()
    from app.seed import seed

    await seed()  # opens + closes its own connection
    await connect_to_mongo(build_indexes=True)
    db = mongodb.db
    now = datetime.now(timezone.utc)

    phone = "9811100001"
    user = await db.users.find_one({"phone": phone})
    if not user:
        res = await db.users.insert_one({
            "full_name": "Load Test Customer", "email": "loadtest.customer@example.com", "phone": phone,
            "password_hash": hash_password("Loadtest@12345"), "role": "customer", "status": "active",
            "phone_verified": True, "phone_verified_at": now, "is_deleted": False, "created_at": now, "updated_at": now,
        })
        user_id = str(res.inserted_id)
    else:
        user_id = str(user["_id"])

    vtype = await db.vehicle_types.find_one({"is_active": {"$ne": False}}, sort=[("_id", 1)])
    service = await db.services.find_one(
        {"is_active": {"$ne": False}, "is_addon": {"$ne": True}, "is_deleted": {"$ne": True}}, sort=[("_id", 1)]
    )
    address = await db.addresses.find_one({"owner_id": user_id})
    if not address:
        res = await db.addresses.insert_one({
            "owner_id": user_id, "label": "Home", "line1": "Load Test Street 1", "city": "Indore", "state": "MP",
            "pincode": "452001", "latitude": 22.7196, "longitude": 75.8577, "is_default": True, "is_deleted": False,
            "created_at": now,
        })
        address_id = str(res.inserted_id)
    else:
        address_id = str(address["_id"])

    card_ids: list[str] = []
    active_card_ids: list[str] = []
    dial_codes: list[str] = []
    try:
        from app.utils.card_codes import new_card_id, new_dial_code
        from app.utils.uuid7 import new_uuid7

        existing = await db.contact_cards.find({"print_run_id": "loadtest"}).to_list(length=50)
        if not existing:
            rows = []
            for position in range(20):
                rows.append({
                    "_id": new_uuid7(), "card_id": new_card_id(), "dial_code": new_dial_code(),
                    "print_run_id": "loadtest", "position": position, "status": "unassigned",
                    "created_at": now, "updated_at": now,
                })
            await db.contact_cards.insert_many(rows)
            existing = rows
        # Half the cards are live (an owner, alerts and calls on) so the
        # ScanPage scenario measures the real scan — settings read, activity
        # buffered — not only the "new card" answer.
        live = sorted(existing, key=lambda r: r.get("position", 0))[:10]
        await db.contact_cards.update_many(
            {"_id": {"$in": [r["_id"] for r in live]}},
            {"$set": {"status": "active", "owner_id": user_id, "alerts_on": True, "calls_on": True,
                      "car_label": "Hyundai i20", "car_colour": "white", "car_plate": "MP09AB1234", "activated_at": now}},
        )
        card_ids = [r["card_id"] for r in existing]
        active_card_ids = [r["card_id"] for r in live]
        dial_codes = [r["dial_code"] for r in existing]
    except ImportError:
        pass  # Contact Card foundation absent — the card scenarios skip

    fixture = {
        "token": create_access_token(user_id, "customer"),
        "customer_id": user_id,
        "address_id": address_id,
        "vehicle_type": str(vtype["_id"]) if vtype else None,
        "service_id": str(service["_id"]) if service else None,
        "card_ids": card_ids,
        "active_card_ids": active_card_ids,
        "dial_codes": dial_codes,
        "db": settings.MONGO_DB_NAME,
    }
    with open(out_path, "w") as fh:
        json.dump(fixture, fh, indent=2)
    print(f"Fixture written to {out_path} (customer {user_id}, {len(card_ids)} cards)")
    mongodb.client.close()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: seed_local.py <fixture-output.json>")
    asyncio.run(main(sys.argv[1]))
