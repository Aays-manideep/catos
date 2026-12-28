import type { DqCheckBody } from "../../lib/types";

/** Numbers rounded for reading: "315501.85591762053" -> "315,501.86", "1.000" -> "1". Dates and text stay as they are. */
export function num(v: unknown): string | null {
  const text = typeof v === "number" ? String(v) : typeof v === "string" ? v.trim() : "";
  // codes with leading zeros ("0001000001") are text, not numbers
  if (!/^-?(0|[1-9]\d*)(\.\d+)?(e[+-]?\d+)?$/i.test(text)) return null;
  const n = Number(text);
  if (!Number.isFinite(n)) return null;
  // keep money looking like money: "219312.30" -> "2,19,312.30", but "1.000" -> "1"
  const dec = text.includes("e") || text.includes("E") ? "" : text.split(".")[1] ?? "";
  const digits = /^0*$/.test(dec) ? 0 : Math.min(dec.length, 2);
  return n.toLocaleString(undefined, { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

const show = (v: unknown): string =>
  Array.isArray(v) ? v.map(show).join(", ") : v === null || v === undefined ? "?"
    : typeof v === "object" ? JSON.stringify(v) : num(v) ?? String(v);

/** A DQX check in plain words, e.g. "quantity is between 1 and 22". Unknown functions show as written. */
export function describeCheck(body: DqCheckBody): string {
  const fn = body.check?.function ?? "check";
  const a = body.check?.arguments ?? {};
  const col = Array.isArray(a.columns) ? (a.columns as unknown[]).map(show).join(" + ") : show(a.column ?? a.col_name ?? "the row");
  const text: Record<string, () => string> = {
    is_not_null: () => `${col} is filled in`,
    is_not_empty: () => `${col} is not empty`,
    is_not_null_and_not_empty: () => `${col} is filled in and not empty`,
    is_in_range: () => `${col} is between ${show(a.min_limit)} and ${show(a.max_limit)}`,
    is_not_in_range: () => `${col} is outside ${show(a.min_limit)} to ${show(a.max_limit)}`,
    is_not_less_than: () => `${col} is at least ${show(a.limit)}`,
    is_not_greater_than: () => `${col} is at most ${show(a.limit)}`,
    is_in_list: () => `${col} is one of ${show(a.allowed)}`,
    is_not_null_and_is_in_list: () => `${col} is filled in and one of ${show(a.allowed)}`,
    is_not_in_future: () => `${col} is not in the future`,
    is_not_in_near_future: () => `${col} is not in the near future`,
    is_older_than_n_days: () => `${col} is older than ${show(a.days)} days`,
    is_valid_date: () => `${col} is a valid date`,
    is_valid_timestamp: () => `${col} is a valid timestamp`,
    regex_match: () => `${col} matches ${show(a.regex)}`,
    is_unique: () => `${col} has no duplicates`,
    sql_expression: () => (typeof a.msg === "string" && a.msg ? a.msg : `rows meet ${show(a.expression)}`),
    // CatOS's own checks against another table
    catos_cross_condition: () => (typeof a.msg === "string" && a.msg ? a.msg : `${col} agrees with ${show(a.ref_table)}`),
    catos_keys_exist: () => (typeof a.msg === "string" && a.msg ? a.msg : `${col} exists in ${show(a.ref_table)}`),
    catos_rows_match: () => (typeof a.msg === "string" && a.msg ? a.msg : `row count matches ${show(a.ref_table)}`),
    catos_totals_match: () => (typeof a.msg === "string" && a.msg ? a.msg : `total of ${col} matches ${show(a.ref_table)}`),
  };
  const words = text[fn]?.() ?? `${fn}(${Object.entries(a).map(([k, v]) => `${k}=${show(v)}`).join(", ")})`;
  return body.filter ? `${words}, where ${body.filter}` : words;
}

/** The function's name as people read it: is_in_range -> "is in range". */
export const fnLabel = (body: DqCheckBody) => (body.check?.function ?? "check").replace(/_/g, " ");

// Databricks' words for common failures -> what it means and what to do (same list as the backend's plain_reason)
const REASONS: [RegExp, string][] = [
  [/table or view not found|TABLE_OR_VIEW_NOT_FOUND/i, "Databricks couldn't find this table. It may have been renamed or dropped, or CatOS can't see it."],
  [/PERMISSION_DENIED|Insufficient privileges|does not have .*privilege|not authori[sz]ed|\b403\b/i, "CatOS isn't allowed to do this in Databricks yet. A workspace admin needs to give its service principal access."],
  [/auth is not configured|Key Vault|secret/i, "CatOS can't sign in to Databricks yet: its access to the key vault is still being set up."],
  [/timed? ?out|TIMEOUT|deadline exceeded/i, "Databricks took too long to answer. Try again in a few minutes."],
  [/(cluster|warehouse|compute).{0,40}(terminated|stopped|not running|unavailable)/i, "The Databricks compute was stopped or unavailable. Try again once it's running."],
];

/** A run's failure in plain words, or "" when it's not one we recognise (then Databricks' message is shown). */
export function plainReason(message: string | null | undefined): string {
  return REASONS.find(([re]) => re.test(message ?? ""))?.[1] ?? "";
}
