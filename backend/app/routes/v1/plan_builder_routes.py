"""Build Your Plan — /api/v1/plans/build (founder 2026-12-18).

  GET  /config     public: the discount tiers (a city's own when ?city= has them) and the per-service cap
  POST /quote      read-only price (optional auth; a visitor is quoted by their city, or by their address)
  POST ""          customer: reprice, save the plan, open the Razorpay checkout;
                   a visitor (not signed in): name + mobile proven by OTP + plate + address -> a payment link
  POST /staff      manager / admin sell it: payment link or cash
  GET/PUT /settings  admin: the discount tiers (default and per city) + the fixed-plans switch

See PlanBuilderService — every price is computed there, never read from the client."""
from typing import Optional

from fastapi import APIRouter, Depends, Query
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_current_user, get_db, get_optional_user, require_manager_or_admin
from app.core.exceptions import ForbiddenException
from app.core.permissions import allow_section
from app.services.center_selection import ensure_city_in_scope, is_restricted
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
async def plan_build_config(city: Optional[str] = Query(default=None, max_length=60), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await PlanBuilderService(db).config(city))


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


@router.post("")
async def plan_build_create(
    payload: PlanBuildCreateRequest,
    current_user: CurrentUser | None = Depends(get_optional_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    """A signed-in customer pays in the page (Razorpay checkout). A visitor
    proves their mobile with the booking OTP and pays through a payment link."""
    service = PlanBuilderService(db)
    if current_user is None:
        result = await service.create_for_guest(payload)
        actor_id, actor_role = result.pop("customer_id"), "customer"
    elif current_user.role != "customer":
        raise ForbiddenException("Staff sell a plan from the Sell Plan screen.")
    else:
        result = await service.create_for_customer(current_user.id, payload)
        actor_id, actor_role = current_user.id, current_user.role
    await AuditService(db).log_action(
        actor_id, actor_role, "BUILD_PLAN_CHECKOUT", "custom_plans", result["custom_plan_id"],
        {"total": result["quote"]["total"], "washes": result["quote"]["total_washes"], "city": result["quote"]["city"], "guest": current_user is None},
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
        {
            "customer_id": plan["customer_id"], "payment": result["payment"], "total": result["quote"]["total"], "city": result["quote"]["city"],
            "tier_discount_amount": result["quote"]["tier_discount_amount"], "extra_discount_percent": result["quote"]["extra_discount_percent"],
            "extra_discount_amount": result["quote"]["extra_discount_amount"], "extra_discount_total": result["quote"]["extra_discount_total"],
        },
    )
    return success(result, "Plan active" if result["payment"] == "cash" else "Payment link ready")


@router.get("/settings", dependencies=[Depends(allow_section("plans_societies", "view"))])
async def plan_build_settings(db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await settings_store.read_all(db))


@router.put("/settings", dependencies=[Depends(allow_section("plans_societies", "edit"))])
async def plan_build_save_settings(
    payload: PlanBuildSettingsRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db),
):
    # A supervisor limited to some centers may change only the discount tiers of THEIR cities — never the company-wide default
    # tiers or the fixed-plans switch.
    if is_restricted(current_user):
        if payload.plan_discount_tiers is not None or payload.fixed_plans_open is not None:
            raise ForbiddenException("The company-wide plan settings are for an admin. You can change your own city's discount tiers.")
        for city in (payload.plan_discount_tiers_by_city or {}):
            await ensure_city_in_scope(db, current_user, city)
    before = await settings_store.read_all(db)
    result = await settings_store.save(
        db, tiers=payload.plan_discount_tiers, tiers_by_city=payload.plan_discount_tiers_by_city,
        fixed_open=payload.fixed_plans_open, actor_id=current_user.id,
    )
    await AuditService(db).log_action(
        current_user.id, current_user.role, "UPDATE_PLAN_BUILDER_SETTINGS", "settings", settings_store.SETTING_KEY,
        {"before": before, "after": result},
    )
    return success(result, "Saved")
