"""Tax settings (12-22): what an admin may save. Typed, so nothing else can be injected into the settings row."""
from typing import Optional

from pydantic import BaseModel, Field


class TaxSettingsUpdate(BaseModel):
    gstin: Optional[str] = Field(default=None, max_length=15)
    legal_name: Optional[str] = Field(default=None, max_length=120)
    state_code: Optional[str] = Field(default=None, max_length=2)
    default_service_rate_percent: float = Field(default=0, ge=0, le=28)
    sac: Optional[str] = Field(default=None, max_length=8)
    effective_from: Optional[str] = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
