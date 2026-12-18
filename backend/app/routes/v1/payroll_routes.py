"""
Captain pay (ARCHITECTURE.md §7.13). Managers reach their OWN center's
captains only (a cross-center id is 403), admins any; a captain reaches only
`/payroll/me`; customers get 403. Every amount is integer paise, every write is
audited, and money writes take a client `idempotency_key` so a double tap lands
once.
"""
from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.core.dependencies import CurrentUser, get_db, require_captain, require_manager_or_admin, require_staff
from app.core.permissions import allow_section
from app.core.responses import paginated, success
from app.schemas.payroll_schema import (
    AdjustmentCreate, AttendanceOverride, CashReceived, CommissionSet, EntryEdit, DepositAction, FinalizeRequest, InvoicePay, KitReturn, KitUpdate, MarkPaidRequest, MarkUnpaidRequest, PaymentCreate,
    PayTermsUpdate, ReasonRequest,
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
