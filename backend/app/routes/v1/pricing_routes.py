from fastapi import APIRouter, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_db, require_admin
from app.core.permissions import allow_section
from app.core.responses import success
from app.schemas.pricing_schema import PricingConfigRequest
from app.services.audit_service import AuditService
from app.services.pricing_service import PricingService

# Kept registered (now with zero routes) in case anything else imports it —
# see finance_routes.router for the same reasoning.
router = APIRouter(prefix="/pricing-config", tags=["Pricing"], dependencies=[Depends(require_admin)])
pricing_section_router = APIRouter(prefix="/pricing-config", tags=["Pricing"])


@pricing_section_router.get("", dependencies=[Depends(allow_section("finance", "view"))])
async def get_pricing_config(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await PricingService(db).get_pricing_config())


@pricing_section_router.put("")
async def set_pricing_config(
    payload: PricingConfigRequest,
    current_user: CurrentUser = Depends(allow_section("finance", "edit")),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    await PricingService(db).set_pricing_config(
        payload.per_km_rate,
        payload.default_captain_service_fee,
        updated_by=current_user.id,
        customer_free_km=payload.customer_free_km,
        customer_per_km_rate=payload.customer_per_km_rate,
        captain_onspot_discount_limit=payload.captain_onspot_discount_limit,
    )
    await AuditService(db).log_action(current_user.id, current_user.role, "UPDATE_PRICING_CONFIG", "settings", None, payload.model_dump(exclude_none=True))
    # Return the flat config shape — same as GET — rather than the raw
    # settings document, which nests these under "value".
    result = await PricingService(db).get_pricing_config()
    return success(result, "Pricing configuration updated")
