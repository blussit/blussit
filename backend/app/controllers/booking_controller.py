import logging
from datetime import datetime

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, PaginationParams
from app.core.exceptions import ForbiddenException
from app.core.responses import paginated, success
from app.utils.response_text import customer_wallet_line, plural, rupees, when_text
from app.schemas.booking_adjust_schema import BookingDiscountRequest
from app.schemas.booking_schema import (
    AddServicesRequest,
    BookingEditRequest,
    BookingGroupCreateRequest,
    BookingAssignCaptainRequest,
    BookingCancelRequest,
    BookingCreateRequest,
    BookingQuoteRequest,
    ManagerQuickBookingRequest,
    BookingRescheduleRequest,
    BookingTipRequest,
    BookingUpdateDetailsRequest,
    CaptainCancelRequest,
    CompleteForCaptainRequest,
    GeoApprovalRequest,
    GeoOverrideRequest,
    HeadingRequest,
    LocationWarningIgnoreRequest,
    ManagerBookingCreateRequest,
    ManagerLogBookingRequest,
    ManagerMarkDoneRequest,
    ManagerStepRequest,
    PhotoCaptureRequest,
    PriorityUpdateRequest,
    QuickBookingRequest,
    ReassignCaptainRequest,
    ReportRiskRequest,
    ResolveIssueRequest,
    VerifyVehicleRequest,
)
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService
from app.services.booking_service import BookingService, redact_for_captain
from app.services.purchase_confirmation_service import PurchaseConfirmationService
from app.services.staff_directory_service import StaffDirectoryService
from app.utils.water_notice import visit_needs_water_power


class BookingController:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.service = BookingService(db)
        self.audit = AuditService(db)
        self.confirmations = PurchaseConfirmationService(db)

    @staticmethod
    def _vehicle_label(bookings: list[dict]) -> str | None:
        """"SUV" / "2 × Sedan, Hatchback" — the car TYPES on the visit."""
        counts: dict[str, int] = {}
        for b in bookings:
            label = b.get("vehicle_type_name") or (b.get("vehicle_snapshot") or {}).get("label") or b.get("vehicle_label")
            if label:
                counts[label] = counts.get(label, 0) + 1
        return ", ".join(label if n == 1 else f"{n} × {label}" for label, n in counts.items()) or None

    async def _issue_ticket(self, reference_id: str, customer_id: str, payload: dict) -> str | None:
        """The public /thank-you ticket. The booking is already saved — a
        failure here must not turn it into an error (FAIL-04)."""
        try:
            # The thank-you page tells the customer to have water and power ready — unless the visit is waterless-only.
            booking = await self.service.repo.find_by_id(reference_id)
            payload = {**payload, "needs_water_power": await visit_needs_water_power(self.db, (booking or {}).get("service_ids") or [])}
            return await self.confirmations.issue("booking", reference_id, customer_id, payload)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("Could not issue the thank-you ticket for booking %s", reference_id)
            return None

    async def _quick_result_with_ticket(self, result: dict, customer_id: str) -> dict:
        # The public /thank-you page reads this ticket, never a raw booking
        # id — same as the older self-service create paths. It carries what
        # the confirmation page shows on any device: payment method, total,
        # the late-cancellation charge in it, and the car type(s).
        bookings = result.get("bookings") or []
        service_names = [
            b.get("combo_name") or ", ".join(b.get("service_names") or [])
            for b in bookings
            if b.get("combo_name") or b.get("service_names")
        ]
        if bookings:
            result["confirmation_token"] = await self._issue_ticket(
                bookings[0]["id"],
                customer_id,
                {
                    "booking_number": " + ".join(result.get("booking_numbers") or []),
                    "scheduled_date": result.get("scheduled_date"),
                    "scheduled_slot": result.get("scheduled_slot"),
                    "service_label": " + ".join(service_names) or None,
                    "service_code": result.get("service_code"),
                    "payment_link": result.get("payment_link"),
                    "awaiting_payment": result.get("awaiting_payment"),
                    "total_amount": result.get("total_amount"),
                    "payment_method": result.get("payment_method") or (bookings[0].get("payment_method") if bookings else None),
                    "cancellation_charge": result.get("cancellation_charge") or 0,
                    "vehicle_type_name": self._vehicle_label(bookings),
                },
            )
        return result

    async def quick_create(self, current_user: CurrentUser | None, payload: QuickBookingRequest):
        """The no-login booking. A signed-in CUSTOMER books under their own
        account (the typed name/phone are ignored in favour of the
        profile); anyone else is found-or-created by phone, but only after
        proving the phone with the confirm-booking OTP."""
        auth = AuthService(self.db)
        signed_in_customer = current_user is not None and current_user.role == "customer"
        if signed_in_customer:
            customer = await auth.users.find_by_id(current_user.id)
            if not customer:
                customer = await auth.ensure_customer_by_phone(payload.customer_phone, payload.customer_name)
            elif not customer.get("phone"):
                # A Google sign-in account has no phone yet — the number
                # typed into the booking becomes the account's, unless it
                # already belongs to someone else (then they must log in
                # with that number instead of quietly taking it over).
                # It must be PROVEN first (same OTP as a guest booking):
                # an unverified claim let anyone attach a stranger's
                # not-yet-registered number to their own Google account,
                # so the real owner's later bookings and OTP logins landed
                # in the claimer's account (and fresh numbers meant endless
                # first-wash prices).
                from app.core.exceptions import BadRequestException
                from app.utils.phone import BUSINESS_NUMBER_MESSAGE, is_business_whatsapp_number

                if is_business_whatsapp_number(payload.customer_phone):
                    raise BadRequestException(BUSINESS_NUMBER_MESSAGE)
                other = await auth.users.find_by_phone(payload.customer_phone)
                if other and str(other["_id"]) != str(customer["_id"]):
                    raise BadRequestException("This mobile number already has an account — log out and log in with that number to book.")
                if not (payload.phone_otp or payload.phone_access_token):
                    await auth.require_phone_proof(payload.customer_phone, None, None)  # the "verify your number" refusal
                await self.service.precheck_quick_booking(payload, source="app")
                await auth.require_phone_proof(payload.customer_phone, payload.phone_otp, payload.phone_access_token)
                from datetime import timezone as _tz

                await auth.users.update_by_id(
                    str(customer["_id"]),
                    {"phone": payload.customer_phone, "phone_verified": True, "phone_verified_at": datetime.now(_tz.utc)},
                )
                customer["phone"] = payload.customer_phone
        else:
            # A guest was quoted the neutral price and never shown any plan
            # (a quote must not reveal one): a wash on a plan the number
            # happens to own must not be spent silently. Plan holders log in
            # to use their plan; a guest booking is always the normal price.
            payload = payload.model_copy(update={"lines": [
                line.model_copy(update={"use_subscription": False, "subscription_id": None, "vehicle_id": None})
                for line in payload.lines
            ]})
            if not (payload.phone_otp or payload.phone_access_token):
                await auth.require_phone_proof(payload.customer_phone, None, None)  # the "verify your number" refusal
            # Checking a code spends it — refuse what we can first, so a
            # corrected retry doesn't need a fresh code.
            await self.service.precheck_quick_booking(payload, source="app")
            await auth.require_phone_proof(payload.customer_phone, payload.phone_otp, payload.phone_access_token)
            customer = await auth.ensure_customer_by_phone(payload.customer_phone, payload.customer_name)
            customer = await auth.mark_phone_proven(customer)
        result = await self.service.create_quick_booking(payload, customer=customer, source="app")
        result = await self._quick_result_with_ticket(result, str(customer["_id"]))
        return success(result, "Booking confirmed" if not result.get("awaiting_payment") else "Finish paying to confirm your booking")

    async def _ensure_manager_books_own_center(self, current_user: CurrentUser, *, address_id: str | None, address=None) -> None:
        """A manager books into THEIR center only — the booking's center is
        resolved from the customer's address, so without this a manager
        could fill another center's slots (and fire its alerts) just by
        typing an address in its area. Admin books anywhere."""
        if current_user.role == "admin":
            return
        center_id = await self.service.staff_booking_center_id(address_id=address_id, address=address)
        if center_id is not None and center_id != current_user.service_center_id:
            raise ForbiddenException("This address is served by another service center — ask an admin to book it there.")

    @staticmethod
    def _staff_center(current_user: CurrentUser, center_id: str | None) -> str | None:
        """The center a staff member picked: an admin any, a manager only their own."""
        if center_id and current_user.role != "admin" and center_id != current_user.service_center_id:
            raise ForbiddenException("You can only book into your own service center.")
        return center_id or None

    async def manager_quick_create(self, current_user: CurrentUser, payload: ManagerQuickBookingRequest):
        """Same quick shape, on a customer's behalf — the phone-in booking."""
        picked = self._staff_center(current_user, payload.service_center_id)
        forced = await self.service.chosen_center(picked) if picked else None
        await self._ensure_manager_books_own_center(current_user, address_id=payload.address_id, address=payload.address)
        customer = await AuthService(self.db).ensure_customer_by_phone(payload.customer_phone, payload.customer_name)
        result = await self.service.create_quick_booking(
            payload, customer=customer, source="staff", allow_pinless=True, forced_center=forced,
            extra_charge=payload.extra_charge or 0.0, extra_charge_note=payload.extra_charge_note,
        )
        # "Discount (If Any)" at booking time, for admin and manager alike: off the whole visit through the one discount writer.
        # The booking already exists, so a refused discount (over the bill) is reported, never a second booking on retry.
        if payload.discount_amount and result.get("bookings"):
            from app.core.exceptions import AppException
            from app.services.booking_adjust_service import BookingAdjustService

            try:
                await BookingAdjustService(self.db).add_discount(
                    result["bookings"][0]["id"], payload.discount_amount, payload.discount_reason,
                    {"id": current_user.id, "role": current_user.role, "center": current_user.service_center_id},
                    scope="visit", default_reason="Discount given when booking",
                )
                result["discount_applied"] = payload.discount_amount
            except AppException as exc:
                result["discount_error"] = exc.message
        for b in result.get("bookings") or []:
            await self.audit.log_action(
                current_user.id, current_user.role, "MANAGER_CREATE_BOOKING", "bookings", b["id"],
                {"customer_id": str(customer["_id"]), **({"extra_charge": payload.extra_charge, "extra_charge_note": payload.extra_charge_note} if payload.extra_charge else {}),
                 **({"discount_amount": payload.discount_amount} if payload.discount_amount else {})},
            )
        if result.get("discount_error"):
            return success(result, f"Booking created, but the discount was not applied: {result['discount_error']}")
        if not result.get("awaiting_payment"):
            return success(result, "Booking created")
        if result.get("payment_link"):
            return success(result, "Payment link sent — the booking confirms once it's paid")
        return success(result, "Booking saved — it confirms once paid online")

    async def manager_log_completed(self, current_user: CurrentUser, payload: ManagerLogBookingRequest):
        """A job the manager already did himself, saved directly as done —
        or, for an admin (who has no center of his own), one logged for
        whichever center he picked."""
        from app.core.exceptions import BadRequestException

        center_id = current_user.service_center_id or payload.service_center_id
        if not center_id:
            raise BadRequestException("Choose a service center")
        result = await self.service.create_manager_logged_visit(
            payload, manager_id=current_user.id, manager_center_id=center_id, actor_role=current_user.role
        )
        for b in result.get("bookings") or []:
            # The manager's discount and tip on the job, before/after
            # (founder: no cap, both count in the total, admin sees them).
            manager_discount = float(b.get("manager_discount") or 0)
            tip = float(b.get("tip_amount") or 0)
            await self.audit.log_action(
                current_user.id, current_user.role, "MANAGER_LOG_COMPLETED", "bookings", b["id"],
                {
                    "customer_id": result.get("customer_id"), "send_whatsapp": payload.send_whatsapp,
                    "captain_id": payload.captain_id, "commission_amount_paise": payload.commission_amount_paise,
                    "discount_amount": payload.discount_amount, "tip_amount": payload.tip_amount,
                    "tip_method": payload.tip_method if payload.tip_amount else None,
                    "before": {"total_amount": round(float(b.get("total_amount") or 0) + manager_discount - tip, 2), "manager_discount": 0, "tip_amount": 0},
                    "after": {"total_amount": float(b.get("total_amount") or 0), "manager_discount": manager_discount, "tip_amount": tip},
                },
            )
        return success(result, "Job logged as done")

    async def manager_mark_done(self, current_user: CurrentUser, booking_id: str, payload: ManagerMarkDoneRequest):
        result = await self.service.manager_mark_done(
            booking_id, current_user.id, current_user.role, current_user.service_center_id, payload.send_whatsapp,
            captain_id=payload.captain_id, commission_amount_paise=payload.commission_amount_paise,
            discount_amount=payload.discount_amount, discount_reason=payload.discount_reason,
            payment_outcome=payload.payment_outcome, amount_received=payload.amount_received,
            payment_method=payload.payment_method, unpaid_reason=payload.unpaid_reason,
        )
        await self.audit.log_action(
            current_user.id, current_user.role, "MANAGER_MARK_DONE", "bookings", booking_id,
            {
                "send_whatsapp": payload.send_whatsapp, "completed": result["completed"], "booking_numbers": result["booking_numbers"],
                "captain_id": payload.captain_id, "commission_amount_paise": payload.commission_amount_paise,
                **({"discount_amount": payload.discount_amount} if payload.discount_amount else {}),
                "payment_outcome": payload.payment_outcome or "not_recorded", "amount_received": payload.amount_received,
            },
        )
        return success(result, "Marked as done")

    async def create(self, current_user: CurrentUser, payload: BookingCreateRequest):
        """The older one-car request shape — priced, planned and parked by the
        same rules as /bookings/quick (see create_self_service_booking)."""
        result = await self.service.create_self_service_booking(current_user.id, payload)
        enriched = await self.service.get_booking(result["id"])
        service_label = enriched.get("combo_name") or ", ".join(enriched.get("service_names") or [])
        # The public /thank-you page reads this ticket, never the raw
        # booking id (see PurchaseConfirmationModel) — issued here, right
        # after a genuinely successful self-service booking, not by the
        # manager-create path (managers never leave their own dashboard).
        result["confirmation_token"] = await self._issue_ticket(
            result["id"], current_user.id,
            {
                "booking_number": result.get("booking_number"),
                "scheduled_date": result.get("scheduled_date"),
                "scheduled_slot": result.get("scheduled_slot"),
                "service_label": service_label or None,
                "service_code": result.get("service_code"),
                "payment_link": result.get("payment_link"),
                "awaiting_payment": result.get("awaiting_payment"),
                "total_amount": result.get("total_amount"),
                "payment_method": result.get("payment_method"),
                "cancellation_charge": result.get("cancellation_charge") or 0,
                "vehicle_type_name": self._vehicle_label([enriched]),
            },
        )
        return success(result, "Booking created successfully" if not result.get("awaiting_payment") else "Finish paying to confirm your booking")

    async def quote(self, current_user: CurrentUser | None, payload: BookingQuoteRequest):
        """The bill before booking, for every booking screen. A signed-in
        customer is quoted as themselves (their plans, their first-time
        status); staff quote the customer who owns customer_phone. An
        anonymous visitor's quote never consults the phone at all (audit
        PAY-15: it told anyone whether a number had booked before) — it is
        the regular price, flagged first_time_pending: the first-wash price
        is confirmed with the verified number when the booking is made."""
        from app.core.exceptions import BadRequestException
        from app.utils.timezone import to_ist

        role = current_user.role if current_user else None
        staff = role in ("manager", "admin")
        customer: dict | None = None
        phone = payload.customer_phone
        users = self.service.user_repo
        if role == "customer":
            customer = await users.find_by_id(current_user.id)
            phone = (customer or {}).get("phone") or phone
        elif staff and phone:
            found = await users.find_by_phone(phone)
            customer = found if found and found.get("role") == "customer" else None
        customer_id = str(customer["_id"]) if customer else None

        address: dict | None = None
        if payload.address_id and customer_id:
            saved = await self.service.address_repo.find_by_id(payload.address_id)
            if saved and saved.get("owner_id") == customer_id:
                address = saved
        elif payload.address and (payload.address.latitude is not None or payload.address.pincode):
            address = payload.address.model_dump()
            address["pincode"] = address.get("pincode") or ""

        log_mode = staff and payload.mode == "log"
        as_of = None
        if log_mode and payload.scheduled_date and payload.service_time:
            try:
                as_of = to_ist(datetime.strptime(f"{payload.scheduled_date} {payload.service_time}", "%Y-%m-%d %H:%M"))
            except ValueError:
                raise BadRequestException("Enter a valid date and time.")
        anonymous = role != "customer" and not staff
        quote = await self.service.quote_visit(
            customer_id=customer_id,
            phone=None if anonymous else phone,
            lines=payload.lines,
            address=address,
            coupon_code=None if log_mode else (payload.coupon_code or "").strip().upper() or None,
            source="staff" if staff else "app",
            log_mode=log_mode,
            as_of=as_of,
            anonymous=anonymous,
            # A pass covers washes inside its period only (PASS-3): quoted
            # for the day being booked, exactly as the booking will be.
            scheduled_date=payload.scheduled_date,
            # A logged job spends only the passes the log will (MGR-01).
            log_center_id=current_user.service_center_id if log_mode else None,
            extra_charge=(payload.extra_charge or 0.0) if staff and not log_mode else 0.0,
            center_id=self._staff_center(current_user, payload.service_center_id) if staff and not log_mode else None,
            city=payload.city,
        )
        return success(quote)

    async def manager_create(self, current_user: CurrentUser, payload: ManagerBookingCreateRequest):
        await self._ensure_manager_books_own_center(current_user, address_id=payload.address_id, address=payload.new_address)
        result = await self.service.create_booking_for_customer(current_user.id, payload)
        await self.audit.log_action(current_user.id, current_user.role, "MANAGER_CREATE_BOOKING", "bookings", result["id"], {"customer_id": payload.customer_id})
        return success(result, "Booking created successfully")

    async def report_risk(self, current_user: CurrentUser, booking_id: str, payload: ReportRiskRequest):
        result = await self.service.report_risk(booking_id, current_user.id, payload.note)
        return success(redact_for_captain(result), "Manager notified")

    async def eligible_captains(self, current_user: CurrentUser, db: AsyncIOMotorDatabase, booking_id: str):
        return success(
            await StaffDirectoryService(db).eligible_captains_for_booking(
                booking_id, db, current_user.role, current_user.service_center_id
            )
        )

    async def get(self, current_user: CurrentUser, booking_id: str):
        return success(
            await self.service.get_booking_with_history(
                booking_id, current_user.id, current_user.role, current_user.service_center_id
            )
        )

    async def list_my_bookings(self, current_user: CurrentUser, status: str | None, pagination: PaginationParams):
        items, total = await self.service.list_for_customer(current_user.id, status, pagination.page, pagination.page_size)
        return paginated(items, pagination.page, pagination.page_size, total)

    async def list_my_jobs(self, current_user: CurrentUser, status: str | None, pagination: PaginationParams, scope: str | None = None):
        items, total = await self.service.list_for_captain(current_user.id, status, pagination.page, pagination.page_size, scope=scope)
        return paginated(items, pagination.page, pagination.page_size, total)

    async def list_for_center(
        self, current_user: CurrentUser, service_center_id: str, extra_filters: dict, pagination: PaginationParams,
        queue: list[dict] | None = None, sort: str | None = None,
    ):
        items, total = await self.service.list_for_center(
            service_center_id, extra_filters, pagination.page, pagination.page_size, current_user.role, current_user.service_center_id,
            queue=queue, sort=sort,
        )
        resp = paginated(items, pagination.page, pagination.page_size, total)
        # The queue's count stops at a cap (counting a center's whole
        # history on every poll was the slow part) — say when it did.
        from app.repositories.booking_repository import BookingRepository

        resp["meta"]["total_capped"] = BookingRepository.is_capped_total(total)
        return resp

    async def list_subscribers_for_center(self, current_user: CurrentUser, service_center_id: str):
        return success(await self.service.list_subscribers_for_center(service_center_id, current_user.role, current_user.service_center_id))

    async def list_all(self, filters: dict, pagination: PaginationParams):
        items, total = await self.service.list_all(filters, pagination.page, pagination.page_size)
        return paginated(items, pagination.page, pagination.page_size, total)

    async def list_recycle_bin(self, pagination: PaginationParams):
        items, total = await self.service.list_recycle_bin(pagination.page, pagination.page_size)
        return paginated(items, pagination.page, pagination.page_size, total)

    async def soft_delete(self, current_user: CurrentUser, booking_id: str):
        result = await self.service.soft_delete_booking(booking_id, current_user.id)
        await self.audit.log_action(current_user.id, current_user.role, "DELETE_BOOKING", "bookings", booking_id, result)
        count = int(result.get("deleted_count") or 1)
        return success(result, f"{plural(count, 'booking')} moved to the recycle bin — you can restore {'it' if count == 1 else 'them'} for 30 days.")

    async def reconcile_slot_counters(self, current_user: CurrentUser, repair: bool):
        result = await self.service.reconcile_slot_counters(repair=repair, actor_id=current_user.id, actor_role=current_user.role)
        if repair:
            await self.audit.log_action(
                current_user.id, current_user.role, "RECONCILE_SLOT_COUNTERS_RUN", "bookings", None,
                {"drift": len(result["drift"]), "repaired": result["repaired"]},
            )
        return success(result, f"{result['repaired']} counter(s) repaired" if repair else f"{len(result['drift'])} counter(s) drifted")

    async def restore(self, current_user: CurrentUser, booking_id: str):
        result = await self.service.restore_booking(booking_id)
        await self.audit.log_action(current_user.id, current_user.role, "RESTORE_BOOKING", "bookings", booking_id, result)
        count = int(result.get("restored_count") or 1)
        return success(result, f"{plural(count, 'booking')} restored from the recycle bin.")

    async def permanently_delete(self, current_user: CurrentUser, booking_id: str, force: bool):
        result = await self.service.permanently_delete_booking(booking_id, force=force)
        await self.audit.log_action(current_user.id, current_user.role, "PERMANENTLY_DELETE_BOOKING", "bookings", booking_id, {**result, "force": force})
        count = int(result.get("deleted_count") or 1)
        return success(result, f"{plural(count, 'booking')} permanently deleted — this cannot be undone.")

    async def assign_captain(self, current_user: CurrentUser, booking_id: str, payload: BookingAssignCaptainRequest):
        result = await self.service.assign_captain(booking_id, payload, current_user.id, current_user.role, current_user.service_center_id)
        await self.audit.log_action(current_user.id, current_user.role, "ASSIGN_CAPTAIN", "bookings", booking_id, {"captain_id": payload.captain_id})
        who = await self._captain_name(payload.captain_id)
        visit = " Every car on the visit goes with them." if result.get("booking_group_id") else ""
        return success(result, f"{who or 'Captain'} assigned to {result.get('booking_number') or 'the booking'}.{visit}")

    async def reassign_captain(self, current_user: CurrentUser, booking_id: str, payload: ReassignCaptainRequest):
        result = await self.service.reassign_captain(booking_id, payload, current_user.id, current_user.role, current_user.service_center_id)
        await self.audit.log_action(current_user.id, current_user.role, "REASSIGN_CAPTAIN", "bookings", booking_id, {"captain_id": payload.captain_id})
        who = await self._captain_name(payload.captain_id)
        return success(result, f"{result.get('booking_number') or 'The booking'} reassigned{f' to {who}' if who else ''}.")

    async def self_assign(self, current_user: CurrentUser, booking_id: str):
        result = await self.service.self_assign(booking_id, current_user.id, current_user.role, current_user.service_center_id)
        await self.audit.log_action(current_user.id, current_user.role, "SELF_ASSIGN_BOOKING", "bookings", booking_id, None)
        return success(result, "Assigned to you")

    async def captain_cancel(self, current_user: CurrentUser, booking_id: str, payload: CaptainCancelRequest):
        result = await self.service.captain_cancel(booking_id, payload, current_user.id)
        return success(redact_for_captain(result), "Booking released back to the queue")

    async def start_heading(self, current_user: CurrentUser, booking_id: str, payload: HeadingRequest):
        result = await self.service.start_heading(booking_id, payload, current_user.id)
        return success(redact_for_captain(result), "Heading to customer")

    async def verify_vehicle(self, current_user: CurrentUser, booking_id: str, payload: VerifyVehicleRequest):
        result = await self.service.verify_vehicle(booking_id, payload, current_user.id)
        return success(redact_for_captain(result), "Vehicle verified")

    async def resolve_issue(self, current_user: CurrentUser, booking_id: str, payload: ResolveIssueRequest):
        result = await self.service.resolve_issue(booking_id, current_user.id, payload.note, current_user.role, current_user.service_center_id)
        await self.audit.log_action(current_user.id, current_user.role, "RESOLVE_BOOKING_ISSUE", "bookings", booking_id, {"note": payload.note})
        return success(result, "Issue marked resolved")

    async def geo_request_approval(self, current_user: CurrentUser, booking_id: str, payload: GeoApprovalRequest):
        result = await self.service.geo_request_approval(booking_id, payload.step, current_user.id, payload.note)
        return success(result, "Nothing to approve — location no longer blocks any step")

    async def geo_override(self, current_user: CurrentUser, booking_id: str, payload: GeoOverrideRequest):
        # Old screens only: location never blocks a step now, so there is
        # nothing to approve or decline — nothing is written or audited.
        result = await self.service.geo_decide(
            booking_id, payload.step, payload.approve, payload.reason, current_user.id, current_user.role, current_user.service_center_id,
        )
        return success(result, "Location no longer blocks any step — nothing to approve")

    async def ignore_location_warning(self, current_user: CurrentUser, booking_id: str, payload: LocationWarningIgnoreRequest):
        result = await self.service.ignore_location_warning(
            booking_id, payload.note, current_user.id, current_user.role, current_user.service_center_id,
        )
        return success(result, "Location warning ignored")

    async def manager_mark_arrived(self, current_user: CurrentUser, booking_id: str, payload: ManagerStepRequest):
        result = await self.service.manager_mark_arrived(
            booking_id, payload.reason, current_user.id, current_user.role, current_user.service_center_id,
        )
        return success(result, "Arrival confirmed")

    async def complete_for_captain(self, current_user: CurrentUser, booking_id: str, payload: CompleteForCaptainRequest):
        result = await self.service.complete_for_captain(
            booking_id, payload.reason, payload.payment, current_user.id, current_user.role, current_user.service_center_id,
            discount_amount=payload.discount_amount, discount_reason=payload.discount_reason,
            payment_outcome=payload.payment_outcome, amount_received=payload.amount_received,
            payment_method=payload.payment_method, unpaid_reason=payload.unpaid_reason,
        )
        return success(result, "Completed for the captain")

    async def record_staff_payment(self, current_user: CurrentUser, booking_id: str, payload):
        result = await self.service.record_staff_payment(
            booking_id, payload.amount, payload.method, payload.note, payload.idempotency_key,
            current_user.id, current_user.role, current_user.service_center_id,
        )
        return success(result, "Payment recorded")

    async def geo_status(self, current_user: CurrentUser, booking_id: str):
        return success(await self.service.geo_status(booking_id, current_user.id, current_user.role, current_user.service_center_id))

    async def update_priority(self, current_user: CurrentUser, booking_id: str, payload: PriorityUpdateRequest):
        result, old_priority = await self.service.update_priority(
            booking_id, payload.priority.value, current_user.id, current_user.role, current_user.service_center_id
        )
        await self.audit.log_action(
            current_user.id, current_user.role, "UPDATE_BOOKING_PRIORITY", "bookings", booking_id,
            {"old": old_priority, "new": payload.priority.value},
        )
        if current_user.role == "captain":
            # A captain may flag his own job's priority — the answer is
            # redacted like every other captain read (no platform margin,
            # no paybacks, no service code).
            result = redact_for_captain(result)
        return success(result, "Priority updated")

    async def capture_before_photo(self, current_user: CurrentUser, booking_id: str, payload: PhotoCaptureRequest):
        result = await self.service.capture_before_photo(booking_id, payload, current_user.id)
        return success(redact_for_captain(result), "Service started")

    async def capture_after_photo(self, current_user: CurrentUser, booking_id: str, payload: PhotoCaptureRequest):
        result = await self.service.capture_after_photo_and_complete(booking_id, payload, current_user.id)
        return success(redact_for_captain(result), "Service completed")

    async def get_group(self, current_user: CurrentUser, booking_group_id: str):
        return success(
            await self.service.get_booking_group(
                booking_group_id, current_user.id, current_user.role, current_user.service_center_id
            )
        )

    async def switch_group_to_cash(self, current_user: CurrentUser, booking_group_id: str):
        result = await self.service.switch_group_to_cash(booking_group_id, current_user.id)
        await self.audit.log_action(
            current_user.id, current_user.role, "VISIT_SWITCHED_TO_CASH", "bookings", booking_group_id, None
        )
        return success(result, "Visit confirmed — pay the captain at your doorstep")

    async def cancel_group(self, current_user: CurrentUser, booking_group_id: str, payload: BookingCancelRequest):
        # The service writes the CANCEL_BOOKING_GROUP audit row itself, so
        # every channel (incl. the WhatsApp bot) leaves one.
        result = await self.service.cancel_booking_group(
            booking_group_id, payload, current_user.id, current_user.role, current_user.service_center_id
        )
        cars = int(result.get("cancelled_count") or 0)
        return success(result, self._cancel_text(None, result, current_user.role, f"Visit ({plural(cars, 'car')})"))

    async def assign_group(self, current_user: CurrentUser, booking_group_id: str, payload: BookingAssignCaptainRequest):
        result = await self.service.assign_captain_to_group(
            booking_group_id, payload, current_user.id, current_user.role, current_user.service_center_id
        )
        await self.audit.log_action(
            current_user.id, current_user.role, "ASSIGN_CAPTAIN_GROUP", "bookings", booking_group_id,
            {"captain_id": payload.captain_id, "vehicles": result["assigned_count"]},
        )
        return success(result, f"{plural(int(result['assigned_count']), 'vehicle')} assigned")

    async def create_group(self, current_user: CurrentUser, payload: BookingGroupCreateRequest):
        result = await self.service.create_self_service_group(current_user.id, payload)
        enriched = await self.service.get_booking_group(
            result["booking_group_id"], current_user.id, current_user.role, current_user.service_center_id
        )
        service_names = [
            b.get("combo_name") or ", ".join(b.get("service_names") or [])
            for b in enriched
            if b.get("combo_name") or b.get("service_names")
        ]
        service_label = " + ".join(service_names)
        result["confirmation_token"] = await self._issue_ticket(
            result["bookings"][0]["id"],
            current_user.id,
            {
                "booking_number": " + ".join(b.get("booking_number", "") for b in result["bookings"]).strip(" +"),
                "scheduled_date": result.get("scheduled_date"),
                "scheduled_slot": result.get("scheduled_slot"),
                "service_label": service_label or None,
                "service_code": result.get("service_code"),
                "payment_link": result.get("payment_link"),
                "awaiting_payment": result.get("awaiting_payment"),
                "total_amount": result.get("total_amount"),
                "payment_method": payload.payment_method.value if payload.payment_method else (result["bookings"][0].get("payment_method")),
                "cancellation_charge": result.get("cancellation_charge") or 0,
                "vehicle_type_name": self._vehicle_label(enriched),
            },
        )
        await self.audit.log_action(
            current_user.id, current_user.role, "CREATE_BOOKING_GROUP", "bookings",
            result["booking_group_id"], {"vehicles": result["vehicle_count"]},
        )
        return success(result, f"{plural(int(result['vehicle_count']), 'vehicle')} booked for one visit")

    async def switch_to_cash(self, current_user: CurrentUser, booking_id: str):
        result = await self.service.switch_to_cash(booking_id, current_user.id)
        await self.audit.log_action(
            current_user.id, current_user.role, "BOOKING_SWITCHED_TO_CASH", "bookings", booking_id, None
        )
        return success(result, "Booking confirmed — pay the captain at your doorstep")

    async def cancel(self, current_user: CurrentUser, booking_id: str, payload: BookingCancelRequest):
        # CANCEL_BOOKING audit: written by the service (every channel).
        result = await self.service.cancel_booking(booking_id, payload, current_user.id, current_user.role, current_user.service_center_id)
        return success(result, self._cancel_text(result.get("booking_number"), result, current_user.role, "Booking"))

    async def _captain_name(self, captain_id: str | None) -> str | None:
        from bson import ObjectId

        if not captain_id or not ObjectId.is_valid(captain_id):
            return None
        doc = await self.db.users.find_one({"_id": ObjectId(captain_id)}, {"full_name": 1})
        return (doc or {}).get("full_name")

    @staticmethod
    def _cancel_text(number: str | None, result: dict, role: str, noun: str) -> str:
        """What a cancel actually did: the booking, the late-cancellation
        charge, the plan wash, and the wallet movement — not just
        "cancelled"."""
        head = f"{noun} {number} cancelled." if number else f"{noun} cancelled."
        charge = result.get("late_cancellation_charge") or {}
        wallet = result.get("wallet") or {}
        line = customer_wallet_line(wallet.get("wallet_line"), role != "customer")
        parts = [head]
        if charge.get("amount"):
            parts.append(f"Late-cancellation charge: {rupees(charge['amount'])}.")
        if line:
            parts.append(line)
        elif not charge.get("amount"):
            parts.append("No charge.")
        forfeited = result.get("plan_wash_forfeited")
        if forfeited is True or (isinstance(forfeited, int) and not isinstance(forfeited, bool) and forfeited > 0):
            parts.append("The plan wash was used up because the slot was less than an hour away.")
        return " ".join(parts)

    async def cancellation_charge_preview(self, current_user: CurrentUser, booking_id: str, whole_visit: bool):
        return success(await self.service.cancellation_charge_preview(
            booking_id, current_user.id, current_user.role, current_user.service_center_id, whole_visit=whole_visit,
        ))

    async def unlock_arrival_code(self, current_user: CurrentUser, booking_id: str):
        result = await self.service.unlock_arrival_code(booking_id, current_user.id, current_user.role, current_user.service_center_id)
        await self.audit.log_action(current_user.id, current_user.role, "UNLOCK_ARRIVAL_CODE", "bookings", booking_id, None)
        return success(result, "Arrival check unlocked")

    async def reschedule(self, current_user: CurrentUser, booking_id: str, payload: BookingRescheduleRequest):
        # RESCHEDULE_BOOKING audit: written by the service (every channel).
        result = await self.service.reschedule_booking(booking_id, payload, current_user.id, current_user.role, current_user.service_center_id)
        where = when_text(payload.scheduled_date, payload.scheduled_slot)
        tail = " It is still waiting for payment." if result.get("status") == "awaiting_payment" else " A captain will be assigned shortly."
        return success(result, f"{result.get('booking_number') or 'Booking'} moved to {where}.{tail}")

    async def set_tip(self, current_user: CurrentUser, booking_id: str, payload: BookingTipRequest):
        before = await self.service.repo.find_by_id(booking_id)
        result = await self.service.set_tip(
            booking_id, payload.tip_amount, current_user.id, current_user.role, current_user.service_center_id, tip_method=payload.tip_method,
            tip_captain_share=payload.tip_captain_share,
        )
        await self.audit.log_action(
            current_user.id, current_user.role, "SET_BOOKING_TIP", "bookings", booking_id,
            {
                "tip_amount": payload.tip_amount, "tip_method": payload.tip_method,
                "tip_captain_share": float(result.get("tip_captain_share") or 0),
                "previous_captain_share": float((before or {}).get("tip_captain_share") or 0),
                "previous": float((before or {}).get("tip_amount") or 0),
                "previous_method": (before or {}).get("tip_method") or ("cash" if float((before or {}).get("tip_amount") or 0) else None),
                "before": {"tip_amount": float((before or {}).get("tip_amount") or 0), "total_amount": float((before or {}).get("total_amount") or 0)},
                "after": {"tip_amount": float(result.get("tip_amount") or 0), "total_amount": float(result.get("total_amount") or 0)},
            },
        )
        return success(result, "Tip saved" if payload.tip_amount > 0 else "Tip removed")

    async def give_discount(self, current_user: CurrentUser, booking_id: str, payload: BookingDiscountRequest):
        """Audited, noticed and recorded by BookingAdjustService."""
        from app.services.booking_adjust_service import BookingAdjustService

        actor = {"id": current_user.id, "role": current_user.role, "center": current_user.service_center_id}
        result = await BookingAdjustService(self.db).set_discount(booking_id, payload, actor)
        if result.get("dry_run"):
            return success(result, "Preview — nothing saved")
        return success(result, result["message"] if result.get("changed") else "Nothing changed")

    async def captain_discount(self, current_user: CurrentUser, booking_id: str, payload):
        """The captain's own on-the-spot discount at the final payment (BookingAdjustService.captain_discount)."""
        from app.services.booking_adjust_service import BookingAdjustService

        actor = {"id": current_user.id, "role": current_user.role, "center": current_user.service_center_id}
        result = await BookingAdjustService(self.db).captain_discount(booking_id, payload, actor)
        if result.get("dry_run"):
            return success(result, "Preview — nothing saved")
        return success(result, result["message"])

    async def resolve_refund_due(self, current_user: CurrentUser, booking_id: str, payload):
        """An admin marks a discount refund as settled by hand (BookingAdjustService.resolve_refund_due)."""
        from app.services.booking_adjust_service import BookingAdjustService

        actor = {"id": current_user.id, "role": current_user.role, "center": current_user.service_center_id}
        result = await BookingAdjustService(self.db).resolve_refund_due(booking_id, payload.note, actor, payload.action)
        message = {"wallet": "Added to the customer's wallet", "none": "Marked as no refund needed"}.get(payload.action, "Refund marked as settled")
        return success(result, message if result.get("changed") else "Nothing was due")

    async def adjustments(self, current_user: CurrentUser, booking_id: str):
        from app.services.booking_adjust_service import BookingAdjustService

        actor = {"id": current_user.id, "role": current_user.role, "center": current_user.service_center_id}
        return success(await BookingAdjustService(self.db).list_adjustments(booking_id, actor))

    async def update_details(self, current_user: CurrentUser, booking_id: str, payload: BookingUpdateDetailsRequest):
        result = await self.service.update_details(booking_id, payload, current_user.role, current_user.service_center_id)
        await self.audit.log_action(
            current_user.id, current_user.role, "UPDATE_BOOKING_DETAILS", "bookings", booking_id,
            payload.model_dump(exclude_unset=True),
        )
        sent = payload.model_dump(exclude_unset=True)
        if not sent:
            return success(result, "Nothing changed — send the notes or alternate contact you want to update.")
        fields = " and ".join(k.replace("_", " ") for k in sent)
        return success(result, f"{result.get('booking_number') or 'Booking'} updated: {fields} saved.")

    async def edit(self, current_user: CurrentUser, booking_id: str | None, payload: BookingEditRequest, *, group_id: str | None = None):
        """The customer's own edit (spec 1.3) — the service writes the history
        rows, the CUSTOMER_EDIT_BOOKING audit row and every message."""
        result = await self.service.edit_booking(
            booking_id, payload, current_user.id, current_user.role, current_user.service_center_id, group_id=group_id,
        )
        if result.get("dry_run"):
            return success(result, "Preview — nothing saved")
        return success(result, "Booking updated" if result.get("changes") else "Nothing changed")

    async def add_extras(self, current_user: CurrentUser, booking_id: str, payload: AddServicesRequest):
        """The customer adds paid add-ons to their own booking (plan wash or not)."""
        result = await self.service.add_services_on_site(
            booking_id, payload.service_ids, payload.quantities, current_user.id, current_user.role, None, note=payload.note,
        )
        return success(result, "Extras added")

    async def addable_services(self, current_user: CurrentUser, booking_id: str):
        return success(await self.service.addable_services(booking_id, current_user.id, current_user.role, current_user.service_center_id))

    async def add_services(self, current_user: CurrentUser, booking_id: str, payload: AddServicesRequest):
        """On-site add-ons (spec 1.4) — audited by the service."""
        result = await self.service.add_services_on_site(
            booking_id, payload.service_ids, payload.quantities, current_user.id, current_user.role, current_user.service_center_id,
            note=payload.note, payment=payload.payment,
        )
        if current_user.role == "captain":
            await self.service.captain_step_position(booking_id, current_user.id, "add_services", payload.latitude, payload.longitude, payload.accuracy_m)
        return success(result, "Services added")
