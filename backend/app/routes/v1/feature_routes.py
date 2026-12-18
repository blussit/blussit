"""Platform feature switches (§7.17). Society Features (default OFF) and the Shop's Live switch (default OFF, admin PUT /admin/shop/live).

* GET /features              PUBLIC, tiny: what the apps may show.
* PUT /admin/features/society   admin only: switch society features on / off.
"""
from fastapi import APIRouter, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, ConfigDict

from app.core.dependencies import CurrentUser, get_current_user, get_db, require_admin
from app.core.responses import success
from app.services.audit_service import AuditService
from app.services.shop_switch import shop_live
from app.services.society_switch import set_society_enabled, society_enabled

router = APIRouter(tags=["Features"])


class SocietySwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


@router.get("/features")
async def public_features(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success({"society_enabled": await society_enabled(db), "shop_live": await shop_live(db)})


@router.put("/admin/features/society", dependencies=[Depends(require_admin)])
async def switch_society(
    payload: SocietySwitchRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db),
):
    before = await society_enabled(db)
    enabled = await set_society_enabled(db, payload.enabled, current_user.id)
    if before != enabled:
        await AuditService(db).log_action(
            current_user.id, current_user.role, "SOCIETY_FEATURES_ON" if enabled else "SOCIETY_FEATURES_OFF", "settings", "platform_features",
            {"society_enabled": enabled, "was": before},
        )
    return success(
        {"society_enabled": enabled},
        "Society features are on" if enabled else "Society features are off — everything society-related is asleep",
    )
