"""Data-retention admin schemas (12-22). Strict: unknown fields are refused."""
from pydantic import BaseModel, ConfigDict


class RetentionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool
