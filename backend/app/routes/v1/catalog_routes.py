from typing import Optional

from fastapi import APIRouter, Depends, File, UploadFile, Query
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.controllers.upload_controller import UploadController
from app.controllers.catalog_controller import CategoryController, ComboOfferController, IncludeItemController, ServiceController
from app.core.permissions import allow_section
from app.services.center_selection import ensure_city_in_scope
from app.core.dependencies import (
    CurrentUser,
    PaginationParams,
    get_catalogue_viewer,
    get_current_user,
    get_db,
    is_catalogue_editor,
)
from app.core.exceptions import BadRequestException
from app.core.responses import success
from app.core.storage import record_photo_upload, save_photo_upload
from app.schemas.catalog_schema import (
    CategoryCreateRequest,
    CategoryUpdateRequest,
    CityPrice,
    ComboOfferCreateRequest,
    ComboOfferUpdateRequest,
    IncludeItemCreateRequest,
    IncludeItemUpdateRequest,
    ServiceCreateRequest,
    ServiceReorderRequest,
    ServiceUpdateRequest,
)

category_router = APIRouter(prefix="/categories", tags=["Categories"])
service_router = APIRouter(prefix="/services", tags=["Services"])
combo_router = APIRouter(prefix="/combo-offers", tags=["Combo Offers"])
include_router = APIRouter(prefix="/service-includes", tags=["Service Includes"])


# Public catalogue reads: switched-off rows (active_only=false) and internal
# fields (a service's captain_fee) are for admins/managers only — anyone
# else asking for them gets the public, active-only view.
@category_router.get("")
async def list_categories(
    active_only: bool = False, viewer: CurrentUser | None = Depends(get_catalogue_viewer), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return await CategoryController(db).list(active_only or not is_catalogue_editor(viewer))


@category_router.post("", dependencies=[Depends(allow_section("services", "edit"))])
async def create_category(payload: CategoryCreateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await CategoryController(db).create(current_user, payload)


@category_router.put("/{category_id}", dependencies=[Depends(allow_section("services", "edit"))])
async def update_category(category_id: str, payload: CategoryUpdateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await CategoryController(db).update(current_user, category_id, payload)


@category_router.delete("/{category_id}", dependencies=[Depends(allow_section("services", "edit"))])
async def delete_category(category_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await CategoryController(db).delete(current_user, category_id)


_IMAGE_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"RIFF")  # JPEG, PNG, WebP
_MAX_IMAGE_BYTES = 5 * 1024 * 1024


@service_router.post("/image", dependencies=[Depends(allow_section("services", "edit"))])
async def upload_catalogue_image(file: UploadFile = File(...), current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """A service photo or a "what's included" tile picture: JPG, PNG or WebP up to 5 MB, on the public
    image storage. The URL it returns goes on the service / tile."""
    if (file.content_type or "") not in ("image/jpeg", "image/png", "image/webp"):
        raise BadRequestException("Only JPG, PNG or WebP images are accepted")
    size = 0
    head = b""
    while chunk := await file.read(1024 * 1024):
        head = head or chunk[:16]
        size += len(chunk)
        if size > _MAX_IMAGE_BYTES:
            raise BadRequestException("The image is too large - keep it under 5 MB")
    if size == 0:
        raise BadRequestException("The uploaded file is empty")
    if not head.startswith(_IMAGE_MAGIC) or (head.startswith(b"RIFF") and head[8:12] != b"WEBP"):
        raise BadRequestException("That file is not a real JPG, PNG or WebP image")
    await file.seek(0)
    await UploadController(db)._count_upload(current_user.id)
    url = await save_photo_upload(file, optimize=True)
    record = await record_photo_upload(db, url, current_user.id, current_user.role, None)
    await db.uploaded_photos.update_one({"_id": record["_id"]}, {"$set": {"purpose": "catalogue"}})  # offered again in the picture picker
    return success({"url": url}, "Image uploaded")


@service_router.get("/images", dependencies=[Depends(allow_section("services", "view"))])
async def catalogue_images(db: AsyncIOMotorDatabase = Depends(get_db)):
    """Pictures already uploaded for the catalogue, newest first. Job photos captains take are never listed."""
    urls: dict[str, None] = {}
    for row in await db.uploaded_photos.find({"purpose": "catalogue"}, {"url": 1}).sort("created_at", -1).to_list(200):
        urls[row["url"]] = None
    for collection in ("services", "categories", "service_include_items", "combo_offers"):
        for row in await db[collection].find({"is_deleted": {"$ne": True}, "image": {"$nin": [None, ""]}}, {"image": 1}).to_list(200):
            urls.setdefault(row["image"], None)
    return success(list(urls)[:200])


@service_router.get("")
async def list_services(
    category_id: Optional[str] = None,
    vehicle_type: Optional[str] = None,
    active_only: bool = True,
    city: Optional[str] = Query(default=None, max_length=60, description="Show this city's prices (public view)"),
    pagination: PaginationParams = Depends(),
    viewer: CurrentUser | None = Depends(get_catalogue_viewer),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    editor = is_catalogue_editor(viewer) and not city  # asking for a city = asking for the customer's view of it
    return await ServiceController(db).list(pagination, category_id, vehicle_type, active_only or not editor, public=not editor, city=city)


@service_router.get("/{service_id}")
async def get_service(service_id: str, city: Optional[str] = Query(default=None, max_length=60), viewer: CurrentUser | None = Depends(get_catalogue_viewer), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await ServiceController(db).get(service_id, public=bool(city) or not is_catalogue_editor(viewer), city=city)


@service_router.post("", dependencies=[Depends(allow_section("services", "edit"))])
async def create_service(payload: ServiceCreateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await ServiceController(db).create(current_user, payload)


@service_router.put("/reorder", dependencies=[Depends(allow_section("services", "edit"))])
async def reorder_services(payload: ServiceReorderRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Put the washes (or the add-ons) in the admin's order — the booking page and the website follow it."""
    return await ServiceController(db).reorder(current_user, payload)


@service_router.put("/{service_id}", dependencies=[Depends(allow_section("services", "edit"))])
async def update_service(service_id: str, payload: ServiceUpdateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await ServiceController(db).update(current_user, service_id, payload)


@service_router.put("/{service_id}/cities/{city:path}", dependencies=[Depends(allow_section("services", "edit"))])
async def set_service_city(service_id: str, city: str, payload: CityPrice, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    """One city's Offered switch and prices. No prices + offered = the same as primary. A supervisor limited to some centers may
    edit only the sheets of the cities those centers belong to (404 for any other city)."""
    await ensure_city_in_scope(db, current_user, city)
    return await ServiceController(db).set_city(current_user, service_id, city, payload)


@service_router.delete("/{service_id}", dependencies=[Depends(allow_section("services", "edit"))])
async def delete_service(service_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await ServiceController(db).delete(current_user, service_id)


@combo_router.get("")
async def list_combo_offers(
    active_only: bool = False, city: Optional[str] = Query(default=None, max_length=60), viewer: CurrentUser | None = Depends(get_catalogue_viewer), db: AsyncIOMotorDatabase = Depends(get_db),
):
    editor = is_catalogue_editor(viewer) and not city
    return await ComboOfferController(db).list(active_only or not editor, public=not editor, city=city)


@combo_router.get("/{combo_id}")
async def get_combo_offer(combo_id: str, city: Optional[str] = Query(default=None, max_length=60), viewer: CurrentUser | None = Depends(get_catalogue_viewer), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await ComboOfferController(db).get(combo_id, public=bool(city) or not is_catalogue_editor(viewer), city=city)


@combo_router.post("", dependencies=[Depends(allow_section("services", "edit"))])
async def create_combo_offer(payload: ComboOfferCreateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await ComboOfferController(db).create(current_user, payload)


@combo_router.put("/{combo_id}", dependencies=[Depends(allow_section("services", "edit"))])
async def update_combo_offer(combo_id: str, payload: ComboOfferUpdateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await ComboOfferController(db).update(current_user, combo_id, payload)


@combo_router.put("/{combo_id}/cities/{city:path}", dependencies=[Depends(allow_section("services", "edit"))])
async def set_combo_city(combo_id: str, city: str, payload: CityPrice, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    await ensure_city_in_scope(db, current_user, city)
    return await ComboOfferController(db).set_city(current_user, combo_id, city, payload)


@combo_router.delete("/{combo_id}", dependencies=[Depends(allow_section("services", "edit"))])
async def delete_combo_offer(combo_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await ComboOfferController(db).delete(current_user, combo_id)


# The "what's included" tiles (a small picture + a tag). The website reads the active ones; admins
# add, rename, re-picture or switch off. A tile still on a service can't be deleted.
@include_router.get("")
async def list_include_items(
    active_only: bool = True, viewer: CurrentUser | None = Depends(get_catalogue_viewer), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return await IncludeItemController(db).list(active_only or not is_catalogue_editor(viewer))


@include_router.post("", dependencies=[Depends(allow_section("services", "edit"))])
async def create_include_item(payload: IncludeItemCreateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await IncludeItemController(db).create(current_user, payload)


@include_router.put("/{item_id}", dependencies=[Depends(allow_section("services", "edit"))])
async def update_include_item(item_id: str, payload: IncludeItemUpdateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await IncludeItemController(db).update(current_user, item_id, payload)


@include_router.delete("/{item_id}", dependencies=[Depends(allow_section("services", "edit"))])
async def delete_include_item(item_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)):
    return await IncludeItemController(db).delete(current_user, item_id)
