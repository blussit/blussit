"""Build Your Plan — /api/v1/plans/build (founder 2026-12-18).

  GET  /config     public: the discount tiers (and the per-service cap)
  POST /quote      read-only price (optional auth; a visitor is quoted too)
  POST ""          customer: reprice, save the plan, open the Razorpay checkout
  POST /staff      manager / admin sell it: payment link or cash
  GET/PUT /settings  admin: the discount tiers + the fixed-plans switch

See PlanBuilderService — every price is computed there, never read from the client."""
from fastapi import APIRouter, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_current_user, get_db, get_optional_user, require_customer, require_manager_or_admin
from app.core.permissions import allow_section
from app.core.responses import success
from app.schemas.plan_builder_schema import (
    PlanBuildCreateRequest,
    PlanBuildQuoteRequest,
    PlanBuildSettingsRequest,
    PlanBuildStaffRequest,
)
from app.services import plan_builder_settings as settings_store
from app.services.audit_service import AuditService
from app.services.plan_builder_service import PlanBuilderService

router = APIRouter(prefix="/plans/build", tags=["Build Your Plan"])


@router.get("/config")
async def plan_build_config(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await PlanBuilderService(db).config())


@router.post("/quote")
async def plan_build_quote(
    payload: PlanBuildQuoteRequest,
    current_user: CurrentUser | None = Depends(get_optional_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """What this plan would cost — the same code that charges for it. Staff
    may name a center; a customer / visitor is priced by their address."""
    role = current_user.role if current_user else None
    return success(await PlanBuilderService(db).quote(
        payload, actor_role=role, actor_center_id=current_user.service_center_id if current_user else None,
        customer_id=current_user.id if current_user and role == "customer" else None,
    ))


@router.post("", dependencies=[Depends(require_customer)])
async def plan_build_create(
    payload: PlanBuildCreateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await PlanBuilderService(db).create_for_customer(current_user.id, payload)
    await AuditService(db).log_action(
        current_user.id, current_user.role, "BUILD_PLAN_CHECKOUT", "custom_plans", result["custom_plan_id"],
        {"total": result["quote"]["total"], "washes": result["quote"]["total_washes"], "city": result["quote"]["city"]},
    )
    return success(result, "Plan ready — complete the payment")


@router.post("/staff", dependencies=[Depends(require_manager_or_admin)])
async def plan_build_staff(
    payload: PlanBuildStaffRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await PlanBuilderService(db).create_for_staff(
        payload, actor_id=current_user.id, actor_role=current_user.role, actor_center_id=current_user.service_center_id,
    )
    plan = result["custom_plan"]
    await AuditService(db).log_action(
        current_user.id, current_user.role, "BUILD_PLAN_SALE", "custom_plans", plan["id"],
        {"customer_id": plan["customer_id"], "payment": result["payment"], "total": result["quote"]["total"], "city": result["quote"]["city"]},
    )
    return success(result, "Plan active" if result["payment"] == "cash" else "Payment link ready")


@router.get("/settings", dependencies=[Depends(allow_section("plans_societies", "view"))])
async def plan_build_settings(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success({"plan_discount_tiers": await settings_store.get_tiers(db), "fixed_plans_open": await settings_store.fixed_plans_open(db)})


@router.put("/settings", dependencies=[Depends(allow_section("plans_societies", "edit"))])
async def plan_build_save_settings(
    payload: PlanBuildSettingsRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await settings_store.save(db, tiers=payload.plan_discount_tiers, fixed_open=payload.fixed_plans_open, actor_id=current_user.id)
    await AuditService(db).log_action(
        current_user.id, current_user.role, "UPDATE_PLAN_BUILDER_SETTINGS", "settings", settings_store.SETTING_KEY, result,
    )
    return success(result, "Saved")
