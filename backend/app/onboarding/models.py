"""Request bodies for onboarding (what the page sends)."""

from typing import Literal, Optional

from pydantic import BaseModel, Field

Cadence = Literal["manual", "hourly", "every_6_hours", "daily", "weekly"]


class SourceIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    source_type: str = Field(..., description="Connector key: unity, snowflake, adls, fake")
    description: Optional[str] = None
    connection_notes: Optional[str] = Field(None, description="Non-secret notes. Secrets stay in .env / Key Vault.")


class SourceUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    description: Optional[str] = None
    connection_notes: Optional[str] = None
    is_active: Optional[bool] = None


class CadenceIn(BaseModel):
    source_system_id: int
    container: str = Field(..., min_length=1)
    schema_name: str = Field(..., min_length=1)
    cadence: Cadence = "daily"


class CadenceUpdate(BaseModel):
    cadence: Optional[Cadence] = None
    is_active: Optional[bool] = None
