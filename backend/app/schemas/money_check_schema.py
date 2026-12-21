"""Request bodies for the admin Money Check / Money Health / Legacy Correction routes (typed: no free-form dicts reach Mongo)."""
from pydantic import BaseModel, ConfigDict, Field

_OID = r"^[0-9a-fA-F]{24}$"
_CODE = r"^(D|X|I)\d{1,2}$"


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class MoneyFixRequest(_Strict):
    code: str = Field(pattern=_CODE)


class MoneyFixItem(_Strict):
    booking_id: str = Field(pattern=_OID)
    code: str = Field(pattern=_CODE)


class MoneyFixSelected(_Strict):
    items: list[MoneyFixItem] = Field(min_length=1, max_length=50)


class MoneyAckRequest(_Strict):
    code: str = Field(pattern=_CODE)
    reason: str = Field(min_length=3, max_length=300)


class MoneyCheckPage(_Strict):
    booking_ids: list[str] = Field(min_length=1, max_length=50)


class PayrollEntryRequest(_Strict):
    captain_id: str = Field(pattern=_OID)
    reason: str = Field(min_length=3, max_length=300)


class PayrollLeaveRequest(_Strict):
    captain_id: str = Field(pattern=_OID)
    reason: str | None = Field(default=None, max_length=300)


class MoneyLedgerSwitch(_Strict):
    """Turn the money event log on / off (Admin → Finance → Money Health)."""
    enabled: bool


class BackfillPreviewRequest(_Strict):
    """Money history backfill: what would a run open? (reads only)"""
    center_id: str | None = Field(default=None, pattern=_OID)


class BackfillRunRequest(_Strict):
    """Money history backfill: open one bounded slice of older bookings (each in its own transaction)."""
    limit: int = Field(default=200, ge=1, le=500)
    center_id: str | None = Field(default=None, pattern=_OID)
    restart: bool = False


class ReviewScanRequest(_Strict):
    """Needs Review: review one slice of bookings and set / clear their 'needs review' markers. `days` None = all bookings."""
    days: int | None = Field(default=90, ge=1, le=3650)
    center_id: str | None = Field(default=None, pattern=_OID)
    cursor: str | None = Field(default=None, pattern=_OID)
    limit: int = Field(default=200, ge=1, le=500)
