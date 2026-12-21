from fastapi import APIRouter, Depends, Path
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_current_user, get_db
from app.core.permissions import allow_section
from app.core.responses import success
from app.schemas.content_schema import CityPageUpdateRequest
from app.services.audit_service import AuditService
from app.services.city_pages_service import CityPagesService

router = APIRouter(prefix="/content/city-pages", tags=["City Pages"])


@router.get("")
async def public_city_pages(db: AsyncIOMotorDatabase = Depends(get_db)):
    """Public — the SEO city landing pages that exist: every served city that is switched on, with its intro, extra
    questions, areas and opening hours (the frontend build reads this to emit one page per city)."""
    return success(await CityPagesService(db).public_pages())


@router.get("/admin", dependencies=[Depends(allow_section("website", "view"))])
async def admin_city_pages(db: AsyncIOMotorDatabase = Depends(get_db)):
    """Every served city's page including switched-off ones (Admin → Website → City Pages)."""
    return success(await CityPagesService(db).admin_pages())


@router.put("/{slug}", dependencies=[Depends(allow_section("website", "edit"))])
async def update_city_page(
    payload: CityPageUpdateRequest,
    slug: str = Path(pattern=r"^[a-z0-9-]{1,60}$"),
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    patch = payload.model_dump(exclude_unset=True)
    result = await CityPagesService(db).save(slug, patch, updated_by=current_user.id)
    await AuditService(db).log_action(
        current_user.id, current_user.role, "UPDATE_CITY_PAGE", "settings", f"city_pages:{slug}", {"slug": slug, "fields": sorted(patch)},
    )
    return success(result, "City page saved")
