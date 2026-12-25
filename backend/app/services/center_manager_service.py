"""A service center's manager: created together with the center, added later to
a center that has none, or given a fresh temporary password.

The password is generated here (never typed by the admin), returned ONCE to
the admin who creates the account, and the manager must replace it at the
first login (must_change_password — see AuthService.create_staff_account).
It is never written to a log or an audit row."""
import logging
import secrets

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.cache_namespaces import bump_centers
from app.core.exceptions import AppException, BadRequestException, NotFoundException
from app.models.enums import UserRole
from app.schemas.service_center_schema import CenterManagerInput
from app.schemas.user_schema import StaffCreateRequest
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService

logger = logging.getLogger(__name__)

# No 0/O/1/l/I — a password read out over a call or off a screen is typed by hand.
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnpqrstuvwxyz23456789"


def generate_temp_password(length: int = 10) -> str:
    while True:
        password = "".join(secrets.choice(_ALPHABET) for _ in range(length))
        if any(c.isdigit() for c in password) and any(c.islower() for c in password) and any(c.isupper() for c in password):
            return password


class CenterManagerService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    async def _center(self, center_id: str) -> dict:
        center = (
            await self.db.service_centers.find_one({"_id": ObjectId(center_id), "is_deleted": {"$ne": True}})
            if ObjectId.is_valid(center_id) else None
        )
        if not center:
            raise NotFoundException("Service center not found")
        return center

    async def _managers_of(self, center: dict) -> list[dict]:
        """Live manager accounts of this center: the one it points to plus any
        manager account attached to it."""
        center_id = str(center["_id"])
        clauses: list[dict] = [{"service_center_id": center_id}]
        if center.get("manager_id") and ObjectId.is_valid(str(center["manager_id"])):
            clauses.append({"_id": ObjectId(str(center["manager_id"]))})
        return await self.db.users.find(
            {"role": UserRole.MANAGER.value, "is_deleted": {"$ne": True}, "$or": clauses}
        ).to_list(None)

    @staticmethod
    def _summary(user: dict) -> dict:
        return {
            "id": str(user["_id"]),
            "full_name": user.get("full_name"),
            "phone": user.get("phone"),
            "email": user.get("email"),
        }

    @staticmethod
    def _login_id(user: dict) -> str:
        return user.get("phone") or user.get("email") or ""

    async def add_manager(self, center_id: str, manager: CenterManagerInput, actor) -> dict:
        """Create the manager account for `center_id` (admin only — the route
        guards it) and return what the admin needs to hand over, once."""
        center = await self._center(center_id)
        if await self._managers_of(center):
            raise BadRequestException("This center already has a manager.")
        temp_password = generate_temp_password()
        payload = StaffCreateRequest(
            full_name=manager.full_name,
            phone=manager.phone,
            email=manager.email,
            password=temp_password,
            role=UserRole.MANAGER,
            service_center_id=center_id,
        )
        # Raises the same plain-words refusals as Admin → Users (duplicate phone/email,
        # the business WhatsApp number, a switched-off center).
        created = await AuthService(self.db).create_staff_account(payload, created_by=actor.id, creator_role="admin")
        if not center.get("manager_id"):
            await self.db.service_centers.update_one({"_id": center["_id"]}, {"$set": {"manager_id": created["id"]}})
            await bump_centers()
        await AuditService(self.db).log_action(
            actor.id, actor.role, "CREATE_STAFF", "users", created["id"],
            {"role": "manager", "service_center_id": center_id, "email": manager.email, "phone": manager.phone, "via": "center"},
            service_center_id=center_id,
        )
        sent, reason = await self._send(manager.phone, temp_password)
        return {
            "manager": self._summary({"_id": ObjectId(created["id"]), **{k: created.get(k) for k in ("full_name", "phone", "email")}}),
            "temp_password": temp_password,
            "login_id": manager.phone,
            "whatsapp_sent": sent,
            "whatsapp_reason": reason,
        }

    async def setup_for_new_center(self, center_id: str, manager: CenterManagerInput, actor) -> dict:
        """The center is already saved; a manager that can't be created must
        never hide that — the answer says exactly why and the center stays."""
        try:
            return {"ok": True, **(await self.add_manager(center_id, manager, actor))}
        except AppException as exc:
            return {"ok": False, "error": exc.message}
        except Exception:  # noqa: BLE001 — never turn a saved center into a 500
            logger.exception("center manager setup failed for %s", center_id)
            return {"ok": False, "error": "The center was saved, but the manager account couldn't be created — add the manager from the center's row."}

    async def reset_password(self, center_id: str, actor) -> dict:
        """A new temporary password for this center's manager, shown once. Not
        sent to the phone on file — the same rule as every staff reset
        (AuthService.staff_reset_staff_password: the admin hands it over)."""
        center = await self._center(center_id)
        managers = await self._managers_of(center)
        if not managers:
            raise NotFoundException("This center has no manager yet.")
        target = next((m for m in managers if str(m["_id"]) == str(center.get("manager_id"))), managers[0])
        temp_password = generate_temp_password()
        await AuthService(self.db).staff_reset_staff_password(str(target["_id"]), temp_password, actor.id, "admin", None)
        await AuditService(self.db).log_action(
            actor.id, actor.role, "RESET_STAFF_PASSWORD", "users", str(target["_id"]),
            {"role": "manager", "via": "center"}, service_center_id=center_id,
        )
        return {"manager": self._summary(target), "temp_password": temp_password, "login_id": self._login_id(target)}

    async def _send(self, phone: str, temp_password: str) -> tuple[bool, str | None]:
        from app.services.whatsapp_service import WhatsAppService

        try:
            outcome = await WhatsAppService(self.db).send_temp_password_outcome(phone, temp_password)
        except Exception:  # noqa: BLE001 — a failed message never undoes the account
            logger.exception("temp password WhatsApp failed")
            return False, "error"
        return bool(outcome.ok), None if outcome.ok else (getattr(outcome, "reason", None) or "not_sent")
