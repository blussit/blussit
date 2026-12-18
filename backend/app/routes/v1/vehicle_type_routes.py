from fastapi import APIRouter, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.controllers.vehicle_type_controller import VehicleTypeController
from app.core.dependencies import CurrentUser, get_catalogue_viewer, get_current_user, get_db, is_catalogue_editor
from app.core.permissions import allow_section
from app.schemas.vehicle_type_schema import VehicleTypeCreateRequest, VehicleTypeUpdateRequest

router = APIRouter(prefix="/vehicle-types", tags=["Vehicle Types"])


@router.get("")
async def list_vehicle_types(
    active_only: bool = False, viewer: CurrentUser | None = Depends(get_catalogue_viewer), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Public — every vehicle/booking/subscription picker across every role
    needs this list. Switched-off types only for admins/managers."""
    return await VehicleTypeController(db).list(active_only or not is_catalogue_editor(viewer))


@router.get("/lookup")
async def lookup_vehicle_types(db: AsyncIOMotorDatabase = Depends(get_db)):
    """Id -> name for EVERY type, deleted ones flagged `removed` — display
    only (names are not sensitive); pickers keep using the plain list."""
    return await VehicleTypeController(db).lookup()


@router.post("", dependencies=[Depends(allow_section("services", "edit"))])
async def create_vehicle_type(
    payload: VehicleTypeCreateRequest, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    return await VehicleTypeController(db).create(current_user, payload)


@router.put("/{vehicle_type_id}", dependencies=[Depends(allow_section("services", "edit"))])
async def update_vehicle_type(
    vehicle_type_id: str,
    payload: VehicleTypeUpdateRequest,
    current_user: CurrentUser = Depends(get_current_user),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    return await VehicleTypeController(db).update(current_user, vehicle_type_id, payload)


@router.delete("/{vehicle_type_id}", dependencies=[Depends(allow_section("services", "edit"))])
async def delete_vehicle_type(
    vehicle_type_id: str, current_user: CurrentUser = Depends(get_current_user), db: AsyncIOMotorDatabase = Depends(get_db)
):
    return await VehicleTypeController(db).delete(current_user, vehicle_type_id)
