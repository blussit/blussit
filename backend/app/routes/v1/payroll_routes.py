"""
Captain pay (ARCHITECTURE.md §7.13). Managers reach their OWN center's
captains only (a cross-center id is 403), admins any; a captain reaches only
`/payroll/me`; customers get 403. Every amount is integer paise, every write is
audited, and money writes take a client `idempotency_key` so a double tap lands
once.
"""
from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import Response
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_db, require_admin, require_captain, require_manager_or_admin, require_staff
from app.core.permissions import allow_section
from app.core.responses import paginated, success
from app.schemas.payroll_schema import (
    AdjustmentCreate, AttendanceOverride, CashReceived, CaptainCashReconcile, CommissionSet, EntryEdit, DepositAction, FinalizeRequest, InvoicePay, KitReturn, KitUpdate, MarkPaidRequest, MarkUnpaidRequest, PaymentCreate,
    PayTermsUpdate, ReasonRequest,
)
from app.schemas.captain_pay_schema import CaptainPayRatesUpdate
from app.schemas.money_check_schema import (
    BackfillPreviewRequest, BackfillRunRequest, MoneyAckRequest, MoneyCheckPage, MoneyFixRequest, MoneyFixSelected, MoneyLedgerSwitch, PayrollEntryRequest,
    PayrollLeaveRequest, ReviewScanRequest,
)
from app.services.payroll_service import PayrollService

router = APIRouter(prefix="/payroll", tags=["Payroll"])

_MONTH = r"^\d{4}-(0[1-9]|1[0-2])$"


def _svc(db: AsyncIOMotorDatabase) -> PayrollService:
    return PayrollService(db)


# ---------------------------------------------------------------- captain's own view


@router.get("/me")
async def my_pay(
    month: str | None = Query(None, pattern=_MONTH), current_user: CurrentUser = Depends(require_captain), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).me(current_user, month))


@router.get("/me/statement")
async def my_statement(
    month: str | None = Query(None, pattern=_MONTH), current_user: CurrentUser = Depends(require_captain), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).me_statement(current_user, month))


@router.get("/me/invoices")
async def my_invoices(
    page: int = Query(1, ge=1, le=10_000), page_size: int = Query(30, ge=1, le=100),
    current_user: CurrentUser = Depends(require_captain), db: AsyncIOMotorDatabase = Depends(get_db),
):
    items, total, totals = await _svc(db).my_invoices(current_user, page, page_size)
    return {**paginated(items, page, page_size, total), "totals": totals}


# ---------------------------------------------------------------- invoices (§7.14)


@router.get("/invoices")
async def list_invoices(
    center_id: str | None = Query(None, max_length=40), captain_id: str | None = Query(None, max_length=40),
    kind: str | None = Query(None, pattern=r"^(salary|commission|petrol|advance|other|allowance)$"),
    status: str | None = Query(None, pattern=r"^(paid|void)$"),
    date_from: str | None = Query(None, alias="from", pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(None, alias="to", pattern=r"^\d{4}-\d{2}-\d{2}$"),
    page: int = Query(1, ge=1, le=10_000), page_size: int = Query(30, ge=1, le=100),
    current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    items, total, totals = await _svc(db).list_invoices(
        current_user, center_id=center_id, captain_id=captain_id, kind=kind, status=status, date_from=date_from, date_to=date_to,
        page=page, page_size=page_size,
    )
    return {**paginated(items, page, page_size, total), "totals": totals}


@router.get("/invoices/{invoice_id}")
async def get_invoice(invoice_id: str, current_user: CurrentUser = Depends(require_staff), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await _svc(db).get_invoice(current_user, invoice_id))


@router.post("/invoices/{invoice_id}/void")
async def void_invoice(
    invoice_id: str, payload: ReasonRequest, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await _svc(db).void_invoice(invoice_id, payload.reason, current_user)
    return success(result, "Invoice already cancelled" if result.get("duplicate") else "Invoice cancelled")


@router.get("/reconcile")
async def reconcile(
    center_id: str | None = Query(None, max_length=40), limit: int = Query(500, ge=1, le=2000),
    current_user: CurrentUser = Depends(allow_section("finance", "view")), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).reconcile(center_id, limit))


@router.get("/captain-cash/mismatches")
async def captain_cash_mismatches(
    center_id: str | None = Query(None, max_length=40), captain_id: str | None = Query(None, max_length=40),
    days: int = Query(90, ge=1, le=365), limit: int = Query(200, ge=1, le=500),
    current_user: CurrentUser = Depends(allow_section("finance", "view")), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Admin only (a supervisor needs the Finance section): completed bookings where the captain is recorded as holding
    more cash than the booking received. Reads only."""
    from app.services.captain_cash_reconcile_service import CaptainCashReconcileService

    from app.services.captain_cash_reconcile_service import scope_of

    return success(await CaptainCashReconcileService(db).preview(
        center_id=center_id, captain_id=captain_id, days=days, limit=limit, center_scope=scope_of(_money_actor(current_user)),
    ))


@router.post("/captain-cash/reconcile")
async def captain_cash_reconcile(
    payload: CaptainCashReconcile, current_user: CurrentUser = Depends(allow_section("finance", "edit")), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Correct the ticked bookings: the captain's held cash drops to what the booking received. Nothing else moves (no
    customer wallet, no totals, no discount record); anything that needs a person's decision comes back unchanged."""
    from app.services.captain_cash_reconcile_service import CaptainCashReconcileService

    result = await CaptainCashReconcileService(db).apply(payload.booking_ids, _money_actor(current_user))
    fixed = len(result["fixed"])
    return success(result, f"{fixed} booking{'s' if fixed != 1 else ''} corrected" if fixed else "Nothing was changed")


# ---------------------------------------------------------------- Money Check / Money Health / Legacy Correction
# docs/MONEY_SINGLE_SOURCE.md §5.4 + §6. Reads need the Finance section (view, scoped to the actor's centers); every Legacy Correction / Leave-As-It-Is is ADMIN ONLY (the admin approves each fix); the
# payroll entries are admin only. The per-booking read the drawer uses is GET /bookings/{id}/money-check.


def _money_actor(user: CurrentUser) -> dict:
    return {"id": user.id, "role": user.role, "center": user.service_center_id, "center_scope": user.center_scope}


@router.get("/money/health")
async def money_health(
    center_id: str | None = Query(None, max_length=40), days: int = Query(30, ge=1, le=90),
    current_user: CurrentUser = Depends(allow_section("finance", "view")), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Money Health: how many bookings of the last N days are clean / need a check / a fix / a decision, per center, plus the
    read-only wallet and coupon-counter checks. Reads only; cached for 60 seconds."""
    from app.services.money_check_service import MoneyCheckService

    return success(await MoneyCheckService(db).health(center_id=center_id, days=days, actor=_money_actor(current_user)))


@router.get("/money/ledger")
async def money_ledger_status(current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    """Is the money event log on? (Admin only.) With it off nothing extra is written."""
    from app.services import money_events

    return success({"enabled": await money_events.enabled(db)})


@router.post("/money/ledger")
async def money_ledger_switch(
    payload: MoneyLedgerSwitch, current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Turn the money event log on or off. Admin only, audited. Switching it on writes nothing by itself: events are written by
    the next money change (and by the admin-run backfill); switching it off stops writing, nothing already written is removed."""
    from app.services import money_events
    from app.services.audit_service import AuditService

    result = await money_events.set_enabled(db, payload.enabled, current_user.id)
    await AuditService(db).log_action(
        current_user.id, current_user.role, "MONEY_LEDGER_ON" if payload.enabled else "MONEY_LEDGER_OFF", "settings", "money_ledger_write", result,
    )
    return success(result, "Money history is on" if payload.enabled else "Money history is off")


# ---- Captain pay rates (plan washes, society washes). Admin-owned data: read by managers/admins, written by admins only, audited. ----


@router.get("/captain-pay-rates")
async def captain_pay_rates(current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    """What a captain earns for a plan wash (per service, per-city override) and for a society wash — rupees. Empty = not set."""
    from app.services import captain_pay

    view = captain_pay.view_rates(await captain_pay.get_rates(db))
    if current_user.role != "admin":
        # A manager reads the rates of HIS center's city only (the default + that city's override), never the company-wide table.
        from bson import ObjectId

        from app.services.city_pricing import center_city, city_key

        center = await db.service_centers.find_one({"_id": ObjectId(current_user.service_center_id)}) if current_user.service_center_id and ObjectId.is_valid(current_user.service_center_id) else None
        mine = city_key(center_city(center)) if center else ""
        for row in view["services"].values():
            row["by_city"] = {c: v for c, v in row["by_city"].items() if mine and city_key(c) == mine}
    return success(view)


@router.put("/captain-pay-rates")
async def set_captain_pay_rates(
    payload: CaptainPayRatesUpdate, current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    from app.services import captain_pay
    from app.services.audit_service import AuditService

    before = captain_pay.view_rates(await captain_pay.get_rates(db))
    rates = await captain_pay.set_rates(db, payload.model_dump(), current_user.id)
    after = captain_pay.view_rates(rates)
    await AuditService(db).log_action(current_user.id, current_user.role, "CAPTAIN_PAY_RATES_SET", "settings", captain_pay.RATES_KEY, {"before": before, "after": after})
    return success(after, "Captain pay rates saved")


# ---- Stage 3: backfill the money history of older bookings, then review the ones whose money does not add up. ADMIN ONLY.
# docs/MONEY_SINGLE_SOURCE.md §6.6 + "How To Review Old Bookings". Nothing here runs by itself and nothing is fixed without an admin's click.


@router.post("/money/backfill/preview")
async def money_backfill_preview(
    payload: BackfillPreviewRequest, current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """What a backfill would open: counts and a few sample bookings. Reads only."""
    from app.services.money_backfill_service import MoneyBackfillService

    return success(await MoneyBackfillService(db).preview(center_id=payload.center_id))


@router.post("/money/backfill/run")
async def money_backfill_run(
    payload: BackfillRunRequest, current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Open ONE slice (≤ 500) of older bookings with an opening line holding the numbers they already have — no number changes.
    Call again until `done`; resumable; a booking that already has a history line is skipped."""
    from app.services.audit_service import AuditService
    from app.services.money_backfill_service import MoneyBackfillService

    result = await MoneyBackfillService(db).run(_money_actor(current_user), limit=payload.limit, center_id=payload.center_id, restart=payload.restart)
    await AuditService(db).log_action(
        current_user.id, current_user.role, "MONEY_BACKFILL_RUN", "settings", "money_backfill_state",
        {**result["slice"], "done": result["done"], "center_id": payload.center_id},
    )
    return success(result, "Money history backfill finished" if result["done"] else "Slice done — run again")


@router.get("/money/backfill/status")
async def money_backfill_status(current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    from app.services.money_backfill_service import MoneyBackfillService

    return success(await MoneyBackfillService(db).status())


@router.post("/money/review/scan")
async def money_review_scan(
    payload: ReviewScanRequest, current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Review one slice of bookings (oldest first) and mark the ones whose money does not add up. Writes only the small
    'needs review' markers; call again with `next_cursor` until `done`."""
    from app.services.money_review_service import MoneyReviewService

    return success(await MoneyReviewService(db).scan(days=payload.days, center_id=payload.center_id, cursor=payload.cursor, limit=payload.limit))


@router.get("/money/review")
async def money_review_list(
    page: int = Query(1, ge=1, le=10000), status: str | None = Query(None, pattern=r"^(fix|decide)$"), code: str | None = Query(None, pattern=r"^[A-Z0-9]{2,8}(,[A-Z0-9]{2,8}){0,9}$"),
    center_id: str | None = Query(None, pattern=r"^[0-9a-fA-F]{24}$"), captain_id: str | None = Query(None, pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Needs Review: the bookings marked by the scan, each with its LIVE suggested fix (what a click would do). 50 per page. `code` may
    be a comma list and `captain_id` narrows to one captain's jobs (the cash dialogs open this same list pre-filtered)."""
    from app.services.money_review_service import MoneyReviewService

    return success(await MoneyReviewService(db).listing(page=page, status=status, code=code, center_id=center_id, captain_id=captain_id))


@router.post("/money/review/fix-selected")
async def money_review_fix_selected(
    payload: MoneyFixSelected, current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Approve the ticked fixes. Each (booking, check) pair is re-read and re-checked at its own click and written guarded on the
    values it read; a payroll-paid booking or a difference that needs a person is refused ('needs decision'), never fixed."""
    from app.services.money_review_service import MoneyReviewService

    result = await MoneyReviewService(db).fix_selected([i.model_dump() for i in payload.items], _money_actor(current_user))
    fixed = len(result["fixed"])
    return success(result, f"{fixed} fix{'es' if fixed != 1 else ''} approved" if fixed else "Nothing was changed")


@router.post("/money/check-page")
async def money_check_page(
    payload: MoneyCheckPage, current_user: CurrentUser = Depends(allow_section("finance", "view")), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """'Check This Page': the full check (with the other tables) for the ≤ 50 visible rows — one batched lookup per table."""
    from app.services.money_check_service import MoneyCheckService

    return success(await MoneyCheckService(db).check_page(payload.booking_ids, _money_actor(current_user)))


@router.post("/money/fix-selected")
async def money_fix_selected(
    payload: MoneyFixSelected, current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Legacy Correction for the ticked (booking, check) pairs — each re-read and re-checked at its own click."""
    from app.services.money_check_service import MoneyCheckService

    result = await MoneyCheckService(db).fix_selected([i.model_dump() for i in payload.items], _money_actor(current_user))
    fixed = len(result["fixed"])
    return success(result, f"{fixed} correction{'s' if fixed != 1 else ''} made" if fixed else "Nothing was changed")


@router.post("/money/{booking_id}/fix")
async def money_fix(
    payload: MoneyFixRequest, booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    from app.services.money_check_service import MoneyCheckService

    result = await MoneyCheckService(db).fix(booking_id, payload.code, _money_actor(current_user))
    return success(result, result["message"])


@router.post("/money/{booking_id}/ack")
async def money_ack(
    payload: MoneyAckRequest, booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """'Leave As It Is': remember that an admin looked at this exact difference and decided to keep it. Changes no number."""
    from app.services.money_check_service import MoneyCheckService

    result = await MoneyCheckService(db).ack(booking_id, payload.code, payload.reason, _money_actor(current_user))
    return success(result, result["message"])


@router.post("/money/{booking_id}/payroll/add-entry")
async def money_payroll_add_entry(
    payload: PayrollEntryRequest, booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """Payroll was already paid for this booking: post ONE new dated entry for the difference (nothing paid is rewritten)."""
    from app.services.money_check_service import MoneyCheckService

    result = await MoneyCheckService(db).payroll_add_entry(booking_id, payload.captain_id, payload.reason, _money_actor(current_user))
    return success(result, "Dated entry added")


@router.post("/money/{booking_id}/payroll/leave")
async def money_payroll_leave(
    payload: PayrollLeaveRequest, booking_id: str = Path(pattern=r"^[0-9a-fA-F]{24}$"),
    current_user: CurrentUser = Depends(require_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    """'Leave Payroll As It Is': remember the decision for this posted / correct pair. Changes no payroll number."""
    from app.services.money_check_service import MoneyCheckService

    result = await MoneyCheckService(db).payroll_leave(booking_id, payload.captain_id, payload.reason, _money_actor(current_user))
    return success(result, "Left as it is")


# ---------------------------------------------------------------- the Salary page


@router.get("/captains")
async def list_captains(
    center_id: str | None = Query(None, max_length=40),
    status: str | None = Query(None, max_length=20),
    basis: str | None = Query(None, pattern=r"^(salary|commission|legacy)$"),
    month: str | None = Query(None, pattern=_MONTH),
    current_user: CurrentUser = Depends(require_manager_or_admin),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).list_captains(current_user, center_id, status, basis, month))


@router.get("/summary")
async def payroll_summary(
    center_id: str | None = Query(None, max_length=40),
    month: str | None = Query(None, pattern=_MONTH),
    current_user: CurrentUser = Depends(require_manager_or_admin),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).summary(current_user, center_id, month))


@router.get("/export.csv")
async def export_csv(
    center_id: str | None = Query(None, max_length=40),
    status: str | None = Query(None, max_length=20),
    basis: str | None = Query(None, pattern=r"^(salary|commission|legacy)$"),
    month: str | None = Query(None, pattern=_MONTH),
    current_user: CurrentUser = Depends(require_manager_or_admin),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    body = await _svc(db).export_csv(current_user, center_id, status, basis, month)
    return Response(
        content=body, media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="blussit-captain-pay.csv"', "Cache-Control": "no-store"},
    )


@router.get("/captains/{captain_id}")
async def captain_detail(captain_id: str, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await _svc(db).captain_detail(captain_id, current_user))


@router.put("/captains/{captain_id}/terms")
async def update_terms(
    captain_id: str, payload: PayTermsUpdate, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).update_terms(captain_id, payload, current_user), "Pay terms saved")


@router.get("/captains/{captain_id}/statement")
async def captain_statement(
    captain_id: str, month: str | None = Query(None, pattern=_MONTH),
    current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).captain_statement(captain_id, month, current_user))


@router.get("/captains/{captain_id}/ledger")
async def captain_ledger(
    captain_id: str,
    kind: str | None = Query(None, max_length=30),
    page: int = Query(1, ge=1, le=10_000),
    page_size: int = Query(30, ge=1, le=100),
    current_user: CurrentUser = Depends(require_manager_or_admin),
    db: AsyncIOMotorDatabase = Depends(get_db),
):
    items, total = await _svc(db).ledger_page(captain_id, current_user, page, page_size, kind)
    return paginated(items, page, page_size, total)


@router.get("/captains/{captain_id}/commissions")
async def captain_commissions(
    captain_id: str, month: str | None = Query(None, pattern=_MONTH),
    current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).captain_commissions(captain_id, month, current_user))


# ---------------------------------------------------------------- money in / out


@router.get("/captains/{captain_id}/pay-preview")
async def pay_preview(
    captain_id: str,
    kind: str = Query(..., pattern=r"^(salary|commission)$"),
    month: str | None = Query(None, pattern=_MONTH),
    date_from: str | None = Query(None, alias="from", pattern=r"^\d{4}-\d{2}-\d{2}$"),
    date_to: str | None = Query(None, alias="to", pattern=r"^\d{4}-\d{2}-\d{2}$"),
    current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).pay_preview(captain_id, kind, month, date_from, date_to, current_user))


@router.get("/captains/{captain_id}/salary-months")
async def salary_months(captain_id: str, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await _svc(db).salary_months(captain_id, current_user))


@router.post("/captains/{captain_id}/pay-invoice")
async def pay_invoice(
    captain_id: str, payload: InvoicePay, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await _svc(db).pay_invoice(captain_id, payload, current_user)
    return success(result, "Payment already recorded" if result.get("duplicate") else "Payment recorded — invoice created")


@router.post("/captains/{captain_id}/payments")
async def record_payment(
    captain_id: str, payload: PaymentCreate, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await _svc(db).record_payment(captain_id, payload, current_user)
    return success(result, "Payment already recorded" if result.get("duplicate") else "Payment recorded")


@router.post("/payments/{ledger_id}/void")
async def void_payment(
    ledger_id: str, payload: ReasonRequest, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await _svc(db).void_payment(ledger_id, payload.reason, current_user)
    return success(result, "Payment already voided" if result.get("duplicate") else "Payment voided")


@router.post("/captains/{captain_id}/adjustments")
async def record_adjustment(
    captain_id: str, payload: AdjustmentCreate, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await _svc(db).record_adjustment(captain_id, payload, current_user)
    return success(result, "Adjustment already recorded" if result.get("duplicate") else "Adjustment recorded")


@router.post("/captains/{captain_id}/attendance")
async def mark_attendance(
    captain_id: str, payload: AttendanceOverride, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).mark_attendance(captain_id, payload, current_user), "Attendance saved")


@router.put("/bookings/{booking_id}/commission")
async def set_booking_commission(
    booking_id: str, payload: CommissionSet, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(
        await _svc(db).set_booking_commission(booking_id, payload.amount_paise, payload.percent, payload.reason, current_user), "Commission saved",
    )


@router.post("/captains/{captain_id}/months/{month}/finalize")
async def finalize_month(
    captain_id: str, month: str, payload: FinalizeRequest | None = None,
    current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await _svc(db).finalize_month(captain_id, month, payload or FinalizeRequest(), current_user)
    return success(result, "Month finalized" if result.get("posted") else "Nothing changed — this month is already up to date")


@router.post("/captains/{captain_id}/deposit")
async def deposit_action(
    captain_id: str, payload: DepositAction, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).deposit_action(captain_id, payload, current_user), "Deposit saved")


@router.put("/captains/{captain_id}/kit")
async def update_kit(
    captain_id: str, payload: KitUpdate, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).update_kit(captain_id, payload, current_user), "Kit saved")


@router.post("/captains/{captain_id}/kit/return")
async def return_kit(
    captain_id: str, payload: KitReturn | None = None, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    return success(await _svc(db).return_kit(captain_id, payload or KitReturn(), current_user), "Kit marked returned")


# ---------------------------------------------------------------- mark paid, cash from captain, one booking (§7.15)


@router.post("/captains/{captain_id}/commissions/mark-paid")
async def mark_commissions_paid(
    captain_id: str, payload: MarkPaidRequest, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await _svc(db).mark_commissions_paid(captain_id, payload.booking_ids, payload.month, payload.reason, current_user)
    return success(result, result["message"])


@router.post("/captains/{captain_id}/commissions/mark-unpaid")
async def mark_commissions_unpaid(
    captain_id: str, payload: MarkUnpaidRequest, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await _svc(db).mark_commissions_unpaid(captain_id, payload.booking_ids, payload.reason, current_user)
    return success(result, result["message"])


@router.get("/captains/{captain_id}/cash")
async def captain_cash(captain_id: str, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await _svc(db).cash_position(captain_id, current_user))


@router.post("/captains/{captain_id}/cash-received")
async def cash_received(
    captain_id: str, payload: CashReceived, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await _svc(db).receive_cash(captain_id, payload.amount_paise, payload.booking_id, payload.note, payload.idempotency_key, current_user)
    return success(result, "Cash already recorded" if result.get("duplicate") else "Cash received recorded")


@router.post("/cash-receipts/{receipt_id}/void")
async def void_cash_receipt(
    receipt_id: str, payload: ReasonRequest, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db),
):
    result = await _svc(db).void_receipt(receipt_id, payload.reason, current_user)
    return success(result, "Already undone" if result.get("duplicate") else "Cash receipt undone")


@router.get("/bookings/{booking_id}/captain-money")
async def booking_captain_money(booking_id: str, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await _svc(db).booking_captain_money(booking_id, current_user))


# ---------------------------------------------------------------- change / delete a previous entry, what is owed (§7.15)


@router.put("/entries/{ledger_id}")
async def edit_entry(ledger_id: str, payload: EntryEdit, current_user: CurrentUser = Depends(allow_section("finance", "edit")), db: AsyncIOMotorDatabase = Depends(get_db)):
    result = await _svc(db).edit_entry(ledger_id, payload.amount_paise, payload.note, payload.reason, current_user)
    return success(result, "Entry changed")


@router.post("/entries/{ledger_id}/delete")
async def delete_entry(ledger_id: str, payload: ReasonRequest, current_user: CurrentUser = Depends(allow_section("finance", "edit")), db: AsyncIOMotorDatabase = Depends(get_db)):
    result = await _svc(db).delete_entry(ledger_id, payload.reason, current_user)
    return success(result, "Entry deleted")


@router.get("/captains/{captain_id}/owed")
async def captain_owed(captain_id: str, current_user: CurrentUser = Depends(require_manager_or_admin), db: AsyncIOMotorDatabase = Depends(get_db)):
    return success(await _svc(db).owed_breakdown(captain_id, current_user))
