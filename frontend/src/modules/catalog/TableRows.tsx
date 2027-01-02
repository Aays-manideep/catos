import { Link } from "react-router";
import { REFRESH, STALE_DAYS, ago, daysSince, dqCanCheck, platformName } from "../../lib/format";
import type { TableUsage } from "../../lib/queries";
import type { CatalogRow, DqScore, DqStats, PersonRef, SlaCheck } from "../../lib/types";
import { TableBadge } from "../../ui/Badge";
import { Icon } from "../../ui/Icons";
import { band, pct } from "../../ui/Quality";

export interface TableFacts { dqOn: boolean; scores?: Record<string, DqScore>; stats?: Record<string, DqStats>; usage?: Record<string, TableUsage>; sla?: Record<string, SlaCheck> }

/**
 * Tables, one line each: name, what it is, where it sits, who owns it, its size, when its data changed and its quality.
 * Long text is cut with "…" and shows in full on hover. As the space narrows (filters open, a phone) columns drop off; name and quality always stay.
 */
export function TableRows({ rows, label, facts, schema = true }: { rows: CatalogRow[]; label: string; facts: TableFacts; schema?: boolean }) {
  const { dqOn, scores = {}, stats = {}, usage = {}, sla = {} } = facts;
  const used = rows.some(t => usage[String(t.id)]);
  return (
    <div className="@container overflow-x-auto" tabIndex={0} role="region" aria-label={label}>
      <table className="tbl one-line">
        <caption className="sr-only">{label}</caption>
        <thead><tr>
          <th>Table</th><th className="@max-[620px]:hidden">Description</th>{schema && <th className="@max-[480px]:hidden">Schema</th>}
          <th className="@max-[1040px]:hidden">Domain</th><th className="@max-[780px]:hidden">Owner</th>
          <th className="text-right @max-[1240px]:hidden">Columns</th><th className="text-right @max-[1120px]:hidden">Rows</th>
          {used && <th className="text-right @max-[1320px]:hidden">Reads</th>}<th className="@max-[940px]:hidden">Data updated</th><th>Quality</th>
        </tr></thead>
        <tbody>{rows.map(t => {
          const id = String(t.id), s = stats[id], late = sla[id]?.state === "late" ? sla[id] : null;
          const days = s ? daysSince(s.last_modified) : null, stale = days !== null && days >= STALE_DAYS;
          const domain = t.domains[0]?.path.join(" › ");
          return (
            <tr key={t.id}>
              <td className="max-w-[300px]"><span className="flex min-w-0 items-center gap-2">
                <span className="shrink-0 text-slate-500" title={`${t.asset_type === "report" ? "Report" : "Table"} in ${platformName(t.source_type)}`}>{t.asset_type === "report" ? <Icon.report size={15} /> : <Icon.table size={15} />}</span>
                <Link to={`/catalog/${t.id}`} className="hit truncate font-semibold" title={t.full_name}>{t.table_name}</Link>
                <TableBadge badge={t.badge} note={t.badge_note} small /></span></td>
              <td className="w-[34%] max-w-0 min-w-[150px] @max-[620px]:hidden"><span className="block truncate text-slate-700" title={t.description ?? undefined}>{t.description || <span className="text-muted">No description yet</span>}</span></td>
              {schema && <td className="max-w-[170px] @max-[480px]:hidden"><span className="block truncate text-slate-700" title={`${t.container}.${t.schema_name}, ${t.source_name}`}>{t.schema_name}</span></td>}
              <td className="max-w-[170px] @max-[1040px]:hidden"><span className="block truncate text-slate-700" title={domain}>{domain ? domain.split(" › ").slice(-1)[0] : <span className="text-muted">None</span>}</span></td>
              <td className="max-w-[140px] @max-[780px]:hidden"><Owner people={t.owners} table={t.full_name} /></td>
              <td className="text-right tabular-nums @max-[1240px]:hidden">{t.asset_type === "report" ? "" : t.column_count}</td>
              <td className="text-right tabular-nums @max-[1120px]:hidden">{s?.row_count != null ? s.row_count.toLocaleString() : ""}</td>
              {used && <td className="text-right tabular-nums @max-[1320px]:hidden" title={usage[id] ? `${usage[id].people} people, last ${usage[id].days} days` : undefined}>{usage[id]?.reads.toLocaleString() ?? ""}</td>}
              <td className="@max-[940px]:hidden"><span className={late ? "font-medium text-red-800" : stale ? "font-medium text-amber-900" : "text-slate-700"}
                title={late ? `Late against its SLA: ${late.text ?? ""}${late.frequency ? ` (${REFRESH[late.frequency].toLowerCase()})` : ""}` : undefined}>
                {s?.last_modified ? ago(s.last_modified) : ""}{late && " · late"}</span></td>
              <td><Quality id={t.id} score={scores[id]} can={dqOn && dqCanCheck(t.source_type) && t.asset_type !== "report"} /></td>
            </tr>);
        })}</tbody>
      </table>
    </div>
  );
}

function Owner({ people, table }: { people: PersonRef[]; table: string }) {
  if (!people.length) return <span className="text-muted">Not assigned</span>;
  const mails = people.map(p => p.email).filter(Boolean).join(",");
  const all = people.map(p => p.name).join(", "), brief = people.map(p => p.name.split("@")[0]).join(", ");   // an email shows as its name part
  return mails ? <a href={`mailto:${mails}?subject=${encodeURIComponent(`About ${table} in CatOS`)}`} className="block truncate" title={`Email ${all}`}>{brief}</a>
    : <span className="block truncate" title={all}>{brief}</span>;
}

/** The score as a short bar with its number; words when there is no score, never a made-up number. */
function Quality({ id, score, can }: { id: number; score?: DqScore; can: boolean }) {
  if (!score || score.score === null) return <span className="text-xs text-muted">{can ? "Not checked" : "Not measured"}</span>;
  const b = band(score.score);
  return (
    <Link to={`/catalog/${id}?tab=quality`} className="flex items-center gap-2 text-inherit no-underline" title={`${b.name}. Checked ${ago(score.checked_at)}`}>
      <span aria-hidden="true" className="h-1.5 w-14 shrink-0 overflow-hidden rounded-full bg-slate-200"><span className="block h-full rounded-full" style={{ width: `${Math.max(score.score, 3)}%`, background: b.ring }} /></span>
      <span className="text-[13px] font-semibold tabular-nums" style={{ color: b.text }}>{pct(score.score)}</span></Link>
  );
}
