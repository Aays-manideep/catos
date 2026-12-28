"""
Compare a new (pending) scan with the current verified metadata, so the admin
can see WHAT CHANGED before verifying. Pure function = easy to test.
"""


def diff_snapshots(current: dict[str, dict], pending: dict[str, dict]) -> dict:
    added_tables = sorted(set(pending) - set(current))
    removed_tables = sorted(set(current) - set(pending))
    changed_tables = []

    for name in sorted(set(current) & set(pending)):
        old_cols, new_cols = current[name]["columns"], pending[name]["columns"]
        added = sorted(set(new_cols) - set(old_cols))
        removed = sorted(set(old_cols) - set(new_cols))
        type_changes = [
            {"column": c, "from": old_cols[c]["data_type"], "to": new_cols[c]["data_type"]}
            for c in sorted(set(old_cols) & set(new_cols))
            if old_cols[c]["data_type"] != new_cols[c]["data_type"]
        ]
        if added or removed or type_changes:
            changed_tables.append({
                "table": name, "added_columns": added, "removed_columns": removed, "type_changes": type_changes,
            })

    return {
        "is_first_scan": not current,
        "added_tables": added_tables,
        "removed_tables": removed_tables,
        "changed_tables": changed_tables,
        "unchanged_tables": len(set(current) & set(pending)) - len(changed_tables),
        "change_count": len(added_tables) + len(removed_tables) + len(changed_tables),
    }
