"""Admin → Pricing → Captain Pay Rates (services/captain_pay.py). Whole rupees; the server re-validates and stores paise."""
from typing import Optional

from pydantic import BaseModel, Field


class ServicePayRate(BaseModel):
    default_rupees: Optional[int] = Field(default=None, ge=0, le=5000)
    by_city: dict[str, int] = Field(default_factory=dict, max_length=60)


class CaptainPayRatesUpdate(BaseModel):
    services: dict[str, ServicePayRate] = Field(default_factory=dict, max_length=500)
    society_per_wash_rupees: Optional[int] = Field(default=None, ge=0, le=5000)
