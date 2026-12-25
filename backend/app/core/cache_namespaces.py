"""Names for app.core.cache namespaces, and one bump_* helper per namespace group —
every writer calls the helper, never `cache.bump()` with a hand-typed string, so a typo
can never silently stop invalidating a namespace. See docs/CACHING_PLAN.md section 3/7
for the full writer-to-namespace map this mirrors.
"""
from app.core import cache

NS_CATALOGUE = "cat"  # services, combo_offers, categories, service_include_items, vehicle_types, city price sheets
NS_CENTERS = "ctr"  # service_centers, service_zones (also bumps NS_CATALOGUE: city -> price-sheet resolution)
NS_SETTINGS = "set"  # booking_policy, pricing_config, platform_features, shop_switch
NS_HOLIDAYS = "hol"  # holidays

# Static namespaces the admin "Clear Cache" button can always reach, even before any slot
# namespace has been created (slot namespaces are per-center and created on first use).
ALL_NAMESPACES = (NS_CATALOGUE, NS_CENTERS, NS_SETTINGS, NS_HOLIDAYS)


def slot_namespace(center_id: str) -> str:
    return f"slot:{center_id}"


# BaseRepository safety net (docs/CACHING_PLAN.md section D #2): every write through the common
# create/update_by_id/update_if/get_or_init/increment_if/push_to_array/soft_delete/restore/
# hard_delete methods bumps the namespace its collection feeds, with NO per-call-site code. This
# does NOT cover a write made via `.collection.xxx` or `db.xxx` directly (the raw sites listed in
# the plan) — those need an explicit call at the call site; see the writer list for exactly which.
_COLLECTION_NAMESPACES: dict[str, tuple[str, ...]] = {
    "services": (NS_CATALOGUE,),
    "combo_offers": (NS_CATALOGUE,),
    "categories": (NS_CATALOGUE,),
    "service_include_items": (NS_CATALOGUE,),
    "vehicle_types": (NS_CATALOGUE,),
    "service_centers": (NS_CENTERS, NS_CATALOGUE),
    "service_zones": (NS_CENTERS,),
    "settings": (NS_SETTINGS,),
    "holidays": (NS_HOLIDAYS,),
}


async def bump_for_collection(collection_name: str) -> None:
    namespaces = _COLLECTION_NAMESPACES.get(collection_name)
    if namespaces:
        await cache.bump(*namespaces)


async def bump_catalogue() -> None:
    await cache.bump(NS_CATALOGUE)


async def bump_centers() -> None:
    # A center/zone write can change which price sheet a city resolves to — invalidate both.
    await cache.bump(NS_CENTERS, NS_CATALOGUE)


async def bump_settings() -> None:
    await cache.bump(NS_SETTINGS)


async def bump_holidays() -> None:
    await cache.bump(NS_HOLIDAYS)


async def bump_slots(*center_ids: str) -> None:
    ids = {c for c in center_ids if c}
    if ids:
        await cache.bump(*[slot_namespace(c) for c in ids])
