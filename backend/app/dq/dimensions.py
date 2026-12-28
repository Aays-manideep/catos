"""
The six data quality dimensions. Every check belongs to one, so a table's quality can be read as
"complete 99%, unique 100%, valid 91%" instead of one number that hides what's wrong.

A check's dimension is worked out from its DQX function when it's suggested, and a steward can change it.
Accuracy is never guessed: it means "matches reality", which needs a comparison against a trusted source,
so only a person can say a check measures it.
"""

from typing import Optional

DIMENSIONS: dict[str, dict] = {
    "completeness": {"label": "Completeness", "question": "Is everything there?"},
    "uniqueness":   {"label": "Uniqueness",   "question": "Is anything duplicated?"},
    "validity":     {"label": "Validity",     "question": "Do values follow the allowed formats and ranges?"},
    "accuracy":     {"label": "Accuracy",     "question": "Do values match reality or a trusted source?"},
    "consistency":  {"label": "Consistency",  "question": "Does it agree with itself and with other tables?"},
    "timeliness":   {"label": "Timeliness",   "question": "Is it fresh enough?"},
}

# DQX check functions -> dimension. Anything not listed is matched by the words in its name (see infer()).
FUNCTIONS = {
    "is_not_null": "completeness", "is_not_empty": "completeness", "is_not_null_and_not_empty": "completeness",
    "is_not_null_and_not_empty_array": "completeness", "is_not_null_and_is_in_list": "completeness",
    "is_unique": "uniqueness", "has_no_duplicates": "uniqueness",
    "is_in_list": "validity", "is_not_in_list": "validity", "is_in_range": "validity", "is_not_in_range": "validity",
    "is_not_less_than": "validity", "is_not_greater_than": "validity", "is_valid_date": "validity",
    "is_valid_timestamp": "validity", "regex_match": "validity", "is_not_in_future": "validity",
    "is_not_in_near_future": "validity", "sql_expression": "validity",
    "is_older_than_n_days": "timeliness", "is_older_than_col2_for_n_days": "timeliness",
    "is_data_fresh": "timeliness", "is_data_fresh_per_time_window": "timeliness",
    "foreign_key": "consistency", "compare_datasets": "consistency", "sql_query": "consistency",
}
KEYWORDS = [("null", "completeness"), ("empty", "completeness"), ("unique", "uniqueness"),
            ("duplicate", "uniqueness"), ("fresh", "timeliness"), ("older_than", "timeliness"),
            ("foreign", "consistency"), ("aggr", "consistency"), ("compare", "consistency")]


def infer(check: dict) -> str:
    """The dimension a DQX check most likely measures (validity when nothing more specific fits)."""
    function = str(((check or {}).get("check") or {}).get("function") or "").lower()
    if function in FUNCTIONS:
        return FUNCTIONS[function]
    for word, dimension in KEYWORDS:
        if word in function:
            return dimension
    return "validity"


def valid(dimension: Optional[str]) -> bool:
    return dimension in DIMENSIONS


def scores(rows: int, checks: list[dict], failed_by_dimension: Optional[dict] = None) -> dict:
    """
    Per dimension: how many checks (error and warn), rows failing its error checks, and the score.
    `checks` = the run's checks with their dimension, criticality and rows broken.
    `failed_by_dimension` = exact counts from the notebook (a row breaking two checks of one dimension counts
    once). Without them (older notebook, older runs) the count is an estimate: the worst single check, which is
    the smallest number of rows that can be failing, so the score shown is the most it can be ("up to").
    """
    out = {}
    for key in DIMENSIONS:
        mine = [c for c in checks if c.get("dimension") == key]
        errors = [c for c in mine if c.get("criticality", "error") != "warn"]
        entry = {"checks": len(mine), "error_checks": len(errors), "rows_failed": None, "score": None, "exact": True,
                 "warn_rows": max((int(c.get("rows") or 0) for c in mine if c.get("criticality") == "warn"), default=0)}
        if errors and rows:
            if failed_by_dimension and key in failed_by_dimension:
                failed = int(failed_by_dimension[key] or 0)
            else:
                failed = max(int(c.get("rows") or 0) for c in errors)
                entry["exact"] = False
            failed = min(failed, rows)
            entry.update(rows_failed=failed, score=round(100.0 * (rows - failed) / rows, 2))
        out[key] = entry
    return out
