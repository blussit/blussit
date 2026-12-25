"""
Convert the site pictures already uploaded (services, tiles, categories, combos,
vehicle types, shop products/banners/categories/combos/offers) to smaller WebP.

    cd backend && .venv/bin/python -m app.scripts.convert_images_to_webp              (dry run, default)
    cd backend && .venv/bin/python -m app.scripts.convert_images_to_webp --apply      (local database only)

What it does, per picture: finds every stored URL that is one of OUR uploads and is a
JPG/PNG, reads the file (R2 or local disk), re-encodes it with the same
`storage.optimize_to_webp` new uploads use, stores the WebP as a NEW object under a new
name, and points every reference at it. It never deletes or overwrites the old file —
the list of replaced originals is printed so they can be removed later, by hand, once
the site has been checked.

Safety:
  * Dry run by default: reads only, writes nothing, prints what would change and the bytes saved.
  * --apply on a database that is not on this machine is refused unless you also pass
    --allow-remote. Do not run it against production without a database backup and a look at
    the dry run first.
  * Idempotent: a picture already converted (recorded in `image_webp_migration`) reuses its
    WebP instead of making a second one; URLs that are already .webp are skipped.
  * Pictures that can't be read, or whose WebP would not be smaller, are left as they are.
"""
import argparse
import asyncio
import uuid
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorClient

from app.core import storage
from app.core.cache_namespaces import bump_catalogue
from app.core.config import settings

COLLECTIONS = [
    "services", "categories", "service_include_items", "combo_offers", "vehicle_types",
    "shop_products", "shop_categories", "shop_collections", "shop_combos", "shop_home_banners", "shop_offers",
]
CONVERTIBLE = (".jpg", ".jpeg", ".png")
LEDGER = "image_webp_migration"


def _urls(node, path=()):
    """Yield (path, url) for every string in a document that is one of our JPG/PNG uploads."""
    if isinstance(node, str):
        if node.lower().split("?")[0].endswith(CONVERTIBLE) and storage.photo_key_for_url(node):
            yield path, node
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _urls(v, path + (k,))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _urls(v, path + (i,))


def _dotted(path) -> str:
    return ".".join(str(p) for p in path)


async def _read(url: str) -> bytes | None:
    key = storage.photo_key_for_url(url)
    if not key:
        return None
    if settings.STORAGE_PROVIDER == "r2":
        return await storage._r2_get(settings.R2_BUCKET_NAME, key)
    path = storage.upload_root() / key.removeprefix("uploads/")
    return path.read_bytes() if path.is_file() else None


async def _write(data: bytes) -> str:
    if settings.STORAGE_PROVIDER == "r2":
        return await storage._r2_upload(data, "webp", "image/webp")
    subdir = storage.upload_root() / "photos"
    subdir.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}.webp"
    (subdir / name).write_bytes(data)
    return f"{(settings.PUBLIC_BASE_URL or storage.LOCAL_FALLBACK_BASE_URL).rstrip('/')}/uploads/photos/{name}"


async def main(apply: bool, allow_remote: bool, limit: int | None, only: list[str] | None) -> None:
    if apply and not settings.mongo_is_local and not allow_remote:
        raise SystemExit("Refusing to --apply: the database is not on this machine. Take a backup, read the dry run, then add --allow-remote.")
    client = AsyncIOMotorClient(settings.MONGO_URI)
    db = client[settings.MONGO_DB_NAME]
    print(f"{'APPLY' if apply else 'DRY RUN'} · database {settings.MONGO_DB_NAME} · storage {settings.STORAGE_PROVIDER}")

    refs: dict[str, list[tuple[str, object, tuple]]] = {}  # url -> [(collection, _id, path)]
    for name in only or COLLECTIONS:
        async for doc in db[name].find({"is_deleted": {"$ne": True}}):
            for path, url in _urls({k: v for k, v in doc.items() if k != "_id"}):
                refs.setdefault(url, []).append((name, doc["_id"], path))
    print(f"{len(refs)} JPG/PNG picture(s) referenced from {sum(len(v) for v in refs.values())} place(s)")

    done = skipped = 0
    before = after = 0
    replaced: list[str] = []
    for url, places in list(refs.items())[: limit or None]:
        known = await db[LEDGER].find_one({"_id": url})
        new_url = known["new_url"] if known else None
        if not new_url:
            raw = await _read(url)
            if raw is None:
                print(f"  skip (can't read): {url}")
                skipped += 1
                continue
            ext = "png" if url.lower().split("?")[0].endswith(".png") else "jpg"
            webp, out_ext = storage.optimize_to_webp(raw, ext)
            if out_ext != "webp" or len(webp) >= len(raw):
                print(f"  skip (no gain): {url}")
                skipped += 1
                continue
            before += len(raw)
            after += len(webp)
            print(f"  {url}: {len(raw) // 1024} KB -> {len(webp) // 1024} KB ({len(places)} place(s))")
            if not apply:
                done += 1
                continue
            new_url = await _write(webp)
            await db[LEDGER].insert_one({"_id": url, "new_url": new_url, "bytes_before": len(raw), "bytes_after": len(webp), "at": datetime.now(timezone.utc)})
        elif not apply:
            print(f"  already converted: {url}")
            continue
        if apply:
            for coll, _id, path in places:
                await db[coll].update_one({"_id": _id}, {"$set": {_dotted(path): new_url}})
        replaced.append(url)
        done += 1

    print(f"\n{done} picture(s) {'converted' if apply else 'would be converted'}, {skipped} left as they are")
    if before:
        print(f"Bytes: {before / 1024:.0f} KB -> {after / 1024:.0f} KB (saves {100 - after * 100 // before}%)")
    if apply and replaced:
        print("\nOriginals now unreferenced (NOT deleted — remove by hand once the site is checked):")
        for u in replaced:
            print("  " + u)
    if apply and replaced:
        await bump_catalogue()
    client.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="write changes (default is a dry run)")
    ap.add_argument("--allow-remote", action="store_true", help="allow --apply on a database that is not local")
    ap.add_argument("--limit", type=int, help="only the first N pictures")
    ap.add_argument("--only", help="comma-separated collection names")
    a = ap.parse_args()
    asyncio.run(main(a.apply, a.allow_remote, a.limit, a.only.split(",") if a.only else None))
