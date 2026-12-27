"""Seeds the ISOLATED QA stack (deploy/lightsail/qa/) with catalogue data, staff accounts (known
passwords) and a pool of test-customer accounts (known passwords, so load/E2E testing never needs
to receive a real OTP at volume). NEVER run this against a shared/real database — it is meant to run
only inside the qa-api container, where MONGO_URI points at the isolated qa-mongo instance.

Refuses to run unless MONGO_URI's host is literally "qa-mongo" — a deliberate, narrow safety check
(not app.seed's mongo_is_local, which this database would fail — it is a docker-compose hostname, not
localhost) so this script cannot be pointed at Atlas or the shared test stack by an env mistake.

  python -m app.scripts.seed_qa                 # seed (idempotent: skips what already exists)
  python -m app.scripts.seed_qa --print-tokens   # also print a ready-to-use bearer token per account
"""
import argparse
import asyncio
import json
import sys
from urllib.parse import urlparse

from app.core.config import settings
from app.core.database import close_mongo_connection, connect_to_mongo, mongodb
from app.core.security import create_access_token, hash_password_async
from app.seed import seed as seed_catalogue

QA_PASSWORD = "Qa-Test-2026!pass"  # same for every seeded account, test-only, never a real credential

STAFF = [
    ("qa-admin@blussit-qa.test", "admin", "QA Admin", None),
]
# Managers/captains are created per service center once the catalogue exists (needs real center ids).
CUSTOMERS = [(f"qa-customer-{i:03d}", f"QA Customer {i:03d}", f"91700000{i:04d}"[-10:]) for i in range(1, 51)]


def _assert_qa_host() -> None:
    host = urlparse(settings.MONGO_URI).hostname or ""
    if host != "qa-mongo":
        raise SystemExit(f"Refusing to run: MONGO_URI host is {host!r}, not the isolated qa-mongo. This script only ever runs inside the QA stack.")


async def _ensure_user(db, *, email: str | None, phone: str | None, role: str, full_name: str, service_center_id: str | None = None) -> dict:
    query = {"email": email} if email else {"phone": phone}
    existing = await db.users.find_one(query)
    if existing:
        return existing
    doc = {
        "full_name": full_name,
        "email": email,
        "phone": phone,
        "role": role,
        "status": "active",
        "password_hash": await hash_password_async(QA_PASSWORD),
        "phone_verified": True,
        "service_center_id": service_center_id,
        "token_version": 0,
    }
    result = await db.users.insert_one({k: v for k, v in doc.items() if v is not None})
    return await db.users.find_one({"_id": result.inserted_id})


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--print-tokens", action="store_true")
    args = ap.parse_args()

    _assert_qa_host()
    await connect_to_mongo()
    db = mongodb.db

    print("Seeding catalogue (centers, services, vehicle types, ...)...")
    await seed_catalogue()
    await connect_to_mongo()  # seed_catalogue() closes the connection when it finishes
    db = mongodb.db

    accounts: list[dict] = []
    for email, role, name, _ in STAFF:
        user = await _ensure_user(db, email=email, phone=None, role=role, full_name=name)
        accounts.append({"role": role, "email": email, "id": str(user["_id"])})

    centers = await db.service_centers.find({"is_deleted": {"$ne": True}}).to_list(20)
    for i, center in enumerate(centers, start=1):
        cid = str(center["_id"])
        mgr = await _ensure_user(db, email=f"qa-manager-{i}@blussit-qa.test", phone=None, role="manager", full_name=f"QA Manager {i}", service_center_id=cid)
        accounts.append({"role": "manager", "email": mgr["email"], "center_id": cid, "id": str(mgr["_id"])})
        for j in range(1, 4):
            phone = f"9{i:01d}{j:01d}0000{i}{j}0"[-10:]
            cap = await _ensure_user(db, email=None, phone=phone, role="captain", full_name=f"QA Captain {i}-{j}", service_center_id=cid)
            accounts.append({"role": "captain", "phone": cap["phone"], "center_id": cid, "id": str(cap["_id"])})

    for slug, name, phone in CUSTOMERS:
        cust = await _ensure_user(db, email=None, phone=phone, role="customer", full_name=name)
        accounts.append({"role": "customer", "phone": cust["phone"], "id": str(cust["_id"])})

    print(f"Seeded/confirmed {len(accounts)} accounts (password for every non-customer-OTP login: {QA_PASSWORD!r}).")
    if args.print_tokens:
        out = [{**a, "access_token": create_access_token(a["id"], a["role"], {"service_center_id": a.get("center_id"), "tv": 0})} for a in accounts]
        with open("/tmp/qa_accounts.json", "w") as fh:
            json.dump(out, fh, indent=2)
        print("Wrote /tmp/qa_accounts.json (accounts + ready-to-use bearer tokens).")
    await close_mongo_connection()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
