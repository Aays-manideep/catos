"""Request bodies for the data quality API."""

from typing import Any, Optional

from pydantic import BaseModel, Field


class RuleUpdate(BaseModel):
    """Change one check. Leave out what stays the same."""
    name: Optional[str] = Field(None, max_length=255)
    criticality: Optional[str] = None          # error | warn
    status: Optional[str] = None               # suggested | active | off
    arguments: Optional[dict[str, Any]] = None  # the DQX check's arguments, e.g. {"column": "qty", "min_limit": 1}
    dimension: Optional[str] = None             # completeness | uniqueness | validity | accuracy | consistency | timeliness


class CheckIn(BaseModel):
    """A check a person adds, in plain terms. CatOS turns it into a DQX check (see service.KINDS)."""
    kind: str                                    # filled | unique | one_of | between | pattern | recent | compare | rule
    column: Optional[str] = Field(None, max_length=255)
    columns: Optional[list[str]] = None          # "unique": one or more columns that together must not repeat
    other_column: Optional[str] = Field(None, max_length=255)   # "compare": the column on the right
    operator: Optional[str] = None               # "compare": < <= = >= > <>
    allowed: Optional[list[str]] = None          # "one_of"
    min_limit: Optional[float] = None            # "between"
    max_limit: Optional[float] = None
    pattern: Optional[str] = Field(None, max_length=500)     # "pattern": a regular expression
    days: Optional[int] = None                   # "recent": newest allowed age in days
    expression: Optional[str] = Field(None, max_length=1000)  # "rule": a SQL condition every row must meet
    description: Optional[str] = Field(None, max_length=255)  # "rule": what it means, in words
    dimension: Optional[str] = None              # "rule" only: which of the six it measures
    criticality: str = "error"                   # error | warn
    name: Optional[str] = Field(None, max_length=255)
    # "combine": two to six of the row conditions above, joined with and / or
    parts: Optional[list[dict[str, Any]]] = Field(None, max_length=6)
    join: Optional[str] = None                   # and | or
    # "match": compare with another table (any schema of the same workspace)
    match: Optional[str] = None                  # keys | rows | totals
    ref_table_id: Optional[int] = None
    ref_column: Optional[str] = Field(None, max_length=255)
    ref_columns: Optional[list[str]] = None      # "keys": the matching columns there, in the same order as columns
    tolerance_pct: Optional[float] = None        # "rows" / "totals": allowed difference in %
    missing: Optional[str] = None                # "condition": rows with no match in the other table pass | fail


class ErrorRecordsIn(BaseModel):
    """What check runs keep of failing rows."""
    keep_samples: bool = True                    # bring back up to 100 failing rows to show in CatOS
    show_text: bool = False                      # show text values in them (else masked)
    quarantine_table: Optional[str] = Field(None, max_length=600)   # catalog.schema.table for every failing row


class PipelineIn(BaseModel):
    """Where the table's pipeline saves each run's result, for CatOS to pick up."""
    results_table: Optional[str] = Field(None, max_length=600)      # catalog.schema.table, empty = nowhere


class ScheduleIn(BaseModel):
    """How often the table's checks run by themselves: daily, weekly, or null for never."""
    cadence: Optional[str] = None


class DetailsIn(BaseModel):
    """A Databricks schema whose tables' size and freshness to read."""
    source_system_id: int
    container: str = Field(..., min_length=1, max_length=255)
    schema_name: str = Field(..., min_length=1, max_length=255)
