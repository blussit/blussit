"""Which washes an add-on may be sold with, and on which car types.

`addon_rules` on an add-on: [{service_id, vehicle_types}]. No rules = sold with every wash (the default). With rules,
the car needs one of those washes on it, and — when that rule names car types — be one of them. Enforced where a car
is priced or added to (BookingService); combos are admin-made bundles and are not judged. What is already on a saved
booking is never re-judged.
"""
from typing import Iterable

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.exceptions import BadRequestException


def addon_allowed(addon: dict, main_ids: Iterable[str], vehicle_type: str | None) -> bool:
    rules = addon.get("addon_rules") or []
    if not rules:
        return True
    mains = {str(i) for i in main_ids}
    return any(
        r.get("service_id") in mains and (not r.get("vehicle_types") or not vehicle_type or vehicle_type in r["vehicle_types"])
        for r in rules
    )


def ensure_addons_allowed(services: list[dict], vehicle_type: str | None, exempt: Iterable[str] = ()) -> None:
    """Every add-on on this car must be sold with one of its washes for its type. `exempt`: add-ons it already has."""
    skip = {str(i) for i in exempt}
    mains = [s for s in services if not s.get("is_addon")]
    main_ids = [str(s["_id"]) for s in mains]
    for service in services:
        if not service.get("is_addon") or str(service.get("_id")) in skip:
            continue
        if not addon_allowed(service, main_ids, vehicle_type):
            wash = mains[0].get("name") if mains else "this wash"
            raise BadRequestException(f"{service.get('name')} isn't offered with {wash} for this car type.")


async def clean_addon_rules(db: AsyncIOMotorDatabase, rules: list | None, own_id: str | None = None) -> list[dict]:
    """What gets stored: real washes only, one row per wash. A wash with variants ("2 bikes", "3 bikes") covers all of
    them — the admin picks the wash, not each count."""
    merged: dict[str, list[str]] = {}
    for rule in rules or []:
        service_id = str(rule.get("service_id") or "")
        types = [str(t) for t in rule.get("vehicle_types") or []]
        wash = await db.services.find_one({"_id": ObjectId(service_id), "is_deleted": {"$ne": True}}) if ObjectId.is_valid(service_id) else None
        if not wash or wash.get("is_addon") or service_id == own_id:
            raise BadRequestException("Choose main services only for an add-on to be offered with.")
        ids = [service_id]
        if wash.get("variant_group"):
            siblings = db.services.find({"variant_group": wash["variant_group"], "is_deleted": {"$ne": True}, "is_addon": {"$ne": True}}, {"_id": 1})
            ids = [str(s["_id"]) async for s in siblings]
        for sid in ids:
            merged[sid] = sorted(set(merged.get(sid, [])) | set(types))
    return [{"service_id": sid, "vehicle_types": types} for sid, types in merged.items()]
