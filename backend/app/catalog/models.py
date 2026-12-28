"""Request bodies for the catalog (data products and domains)."""

from typing import Optional

from pydantic import BaseModel, Field


class DataProductIn(BaseModel):
    """A data product. It starts as a draft and may start empty: tables (table_ids and/or cadence_source_ids)
    can be added in the onboarding flow's next step. Publishing needs at least one."""
    name: str = Field(..., min_length=1, max_length=100)
    description: Optional[str] = None
    owner: Optional[str] = None
    purpose: Optional[str] = Field(None, description="The business question it answers")
    used_by: Optional[str] = Field(None, description="Who uses it: teams, dashboards, models")
    refresh: Optional[str] = Field(None, description="realtime, hourly, daily, weekly, monthly or on_demand")
    cadence_source_ids: list[int] = Field(default_factory=list, description="Whole scanned schemas in this product")
    table_ids: list[int] = Field(default_factory=list, description="Single tables or reports, from any source")
    market_ids: list[int] = Field(default_factory=list, description="Regions and markets it applies to")
    product_type: Optional[str] = Field(None, description="bronze, silver, gold, analytical or source_system")
    domain_id: Optional[int] = Field(None, description="The domain or subdomain it belongs to")


class DataProductUpdate(BaseModel):
    """Only what you send changes. A list replaces what's there."""
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    description: Optional[str] = None
    owner: Optional[str] = None
    purpose: Optional[str] = None
    used_by: Optional[str] = None
    refresh: Optional[str] = None
    cadence_source_ids: Optional[list[int]] = None
    table_ids: Optional[list[int]] = None
    market_ids: Optional[list[int]] = None
    product_type: Optional[str] = None
    domain_id: Optional[int] = Field(None, description="Send null to take it out of its domain")


class MarketIn(BaseModel):
    kind: str = Field(..., description="region or market")
    name: str = Field(..., min_length=1, max_length=100)
    region_id: Optional[int] = Field(None, description="A market's region (optional)")


class MarketUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    region_id: Optional[int] = Field(None, description="0 = no region")


class DomainIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    parent_id: Optional[int] = Field(None, description="The level above; empty = a new line of business (level 1)")
    description: Optional[str] = None
    owner: Optional[str] = None
    data_product_ids: list[int] = Field(default_factory=list, description="The data products in this domain")


class DomainUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=100)
    parent_id: Optional[int] = None
    clear_parent: bool = Field(False, description="Make it a line of business (level 1)")
    description: Optional[str] = None
    owner: Optional[str] = None
    data_product_ids: Optional[list[int]] = None


class AccessRequestIn(BaseModel):
    table_id: Optional[int] = Field(None, description="Ask for one table...")
    data_product_id: Optional[int] = Field(None, description="...or for a whole data product")
    access: str = Field("read", description="read or write")
    reason: str = Field(..., min_length=1, max_length=2000)


class AccessDecision(BaseModel):
    approve: bool
    note: Optional[str] = Field(None, max_length=2000)



class TableNotesUpdate(BaseModel):
    """Only the fields you send change. Send null (or "") to clear one."""
    description: Optional[str] = Field(None, description="Shown instead of the source's description")
    badge: Optional[str] = Field(None, description="certified, deprecated, or null for none")
    badge_note: Optional[str] = Field(None, description="Why it's certified or deprecated")
    replaced_by: Optional[str] = Field(None, description="Deprecated: the full name of the table to use instead")
    tags: Optional[list[str]] = Field(None, description="The table's tags, all of them (replaces the list)")
    owners: Optional[list[str]] = Field(None, description="Emails of the table's own owners (replaces the list)")
    version: Optional[int] = Field(None, description="The version your page showed (curation.version). If someone "
                                                     "saved since, nothing is saved and you get 409")


class GlossaryTermIn(BaseModel):
    name: Optional[str] = Field(None, max_length=120)
    definition: Optional[str] = Field(None, max_length=2000)
    domain_id: Optional[int] = None
    owner: Optional[str] = Field(None, max_length=255)


class ColumnTermIn(BaseModel):
    term_id: Optional[int] = Field(None, description="The glossary term this column holds; null unlinks it")


class ColumnNoteIn(BaseModel):
    description: Optional[str] = Field(None, description="Empty or null clears it")
    expected: Optional[str] = Field(None, description="What the description said on your page (null = it had none "
                                                      "in CatOS). If sent and it changed since, you get 409")


class TablePromisesIn(BaseModel):
    """A table's SLA, data promises and quality targets. The whole set is saved (send what the page shows)."""
    sla_frequency: Optional[str] = Field(None, description="realtime, hourly, daily, weekly, monthly or on_demand")
    sla_ready_by: Optional[str] = Field(None, description="Time of day the data is ready, HH:MM (24-hour)")
    sla_note: Optional[str] = None
    promises: list[str] = Field(default_factory=list, description="Short commitments, e.g. 'customer_id is never empty'")
    targets: dict[str, Optional[float]] = Field(default_factory=dict, description="Target % per quality dimension")
    version: Optional[int] = Field(None, description="The version your page showed; a newer one means someone saved")


class LifecycleAction(BaseModel):
    action: str = Field(..., description="publish, withdraw, send_back, certify or revoke")
    note: Optional[str] = Field(None, description="Why (required to send back or revoke)")
