import { Link } from "react-router";
import { REFRESH, STALE_DAYS, ago, bytes, daysSince, dqCanCheck, platformName } from "../../lib/format";
import type { CatalogRow, DqScore, DqStats, PersonRef, SlaCheck } from "../../lib/types";
import { Labels, TableBadge } from "../../ui/Badge";
import { PlatformTile } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { ScoreRing } from "../../ui/Quality";
import type { TableUsage } from "../../lib/queries";

/**
 * One table as a card, laid out like the Discover sketch in the CatOS design:
 *   left   the table's name and description, then its data owner and data steward
 *   right  the system it lives in, its usage trend and its DQ score, with a mail button to its people
 * The DQ score is the table's latest DQX run (% of rows with no errors). Usage and an unchecked table's score
 * show as empty, so the card never shows a number nobody calculated.
 */
export function TableCard({ t, dqOn, dq, stats, usage, sla }: { t: CatalogRow; dqOn: boolean; dq?: DqScore; stats?: DqStats; usage?: TableUsage; sla?: SlaCheck }) {
  const checkable = dqCanCheck(t.source_type);   // DQX only runs on Databricks tables
  const emails = [...new Set([...t.owners, ...t.stewards].map(p => p.email).filter((e): e is string => !!e))];
  const mail = emails.length
    ? `mailto:${emails.join(",")}?subject=${encodeURIComponent(`About ${t.full_name} in CatOS`)}` : null;
  const context = [t.domains[0]?.path.join(" › "), t.data_products.map(p => p.name).join(", ")].filter(Boolean).join(" · ");

  return (
    <li className="card lift flex min-w-0 gap-5 p-5 max-sm:flex-col">
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="m-0 min-w-0 text-[19px] leading-tight font-semibold tracking-tight">
            <Link to={`/catalog/${t.id}`} className="hit break-all">{t.table_name}</Link></h3>
          <TableBadge badge={t.badge} note={t.badge_note} small />
        </div>
        <div className="mono -mt-1 truncate text-xs text-muted" title={t.full_name}>{t.container}.{t.schema_name}</div>
        {t.badge === "deprecated" && (
          <p className="m-0 text-[13px] font-medium text-amber-900">Don't build on this table{t.replaced_by ? <>: use <span className="mono break-all">{t.replaced_by.split(".").pop()}</span> instead</> : ""}.</p>)}
        <p className="clamp-2 m-0 text-[13.5px] leading-relaxed text-slate-700">
          {t.description || <span className="text-muted">No description yet.</span>}</p>
        <Labels labels={t.labels} max={4} />
        <dl className="m-0 mt-auto flex flex-col gap-1 pt-1 text-[13px]">
          <Person label="Data owner" people={t.owners} />
          <Person label="Data steward" people={t.stewards} />
        </dl>
        <div className="truncate text-xs text-muted">{context && <>{context} · </>}{t.asset_type === "report" ? "Report" : `${t.column_count} columns`} · scanned {ago(t.scanned_at)}</div>
        {stats && <Freshness stats={stats} />}
        {sla && (sla.state === "late" || sla.state === "on_time") && (
          <div className={`flex items-center gap-1.5 text-xs font-medium ${sla.state === "late" ? "text-red-800" : "text-green-800"}`} title={sla.text}>
            <Icon.clock size={13} />{sla.state === "late" ? "Late against its SLA" : "On time"}
            <span className="font-normal text-muted">· {sla.frequency ? REFRESH[sla.frequency].toLowerCase() : ""}{sla.ready_by ? ` by ${sla.ready_by}` : ""}</span>
          </div>)}
      </div>

      <div className="flex w-[148px] shrink-0 flex-col items-center gap-3 border-l border-slate-100 pl-5 text-center max-sm:w-full max-sm:flex-row max-sm:flex-wrap max-sm:justify-between max-sm:border-t max-sm:border-l-0 max-sm:pt-4 max-sm:pl-0">
        <div className="flex flex-col items-center gap-1">
          <span className="text-[11px] font-semibold text-muted">System</span>
          <PlatformTile type={t.source_type} size={30} />
          <span className="max-w-[140px] truncate text-xs font-medium" title={`${platformName(t.source_type)} · ${t.source_name}`}>{platformName(t.source_type)}</span>
        </div>
        {usage && (
          <Link to={`/catalog/${t.id}?tab=usage`} className="flex flex-col items-center gap-0.5 rounded-lg text-inherit no-underline max-sm:hidden"
                title={`Read from Databricks ${ago(usage.read_at)}`}>
            <span className="text-[11px] font-semibold text-muted">Usage</span>
            <span className="text-[15px] font-semibold tabular-nums">{usage.reads.toLocaleString()}</span>
            <span className="text-[11px] leading-tight text-muted">{usage.reads === 1 ? "read" : "reads"} · {usage.people} {usage.people === 1 ? "person" : "people"}<br />last {usage.days} days</span>
          </Link>)}
        <div className="flex items-end gap-2">
          {mail && <a href={mail} className="icon-btn h-9 w-9 text-sky-700" aria-label={`Email the owner and steward of ${t.table_name}`}
                      title={`Email ${emails.join(", ")}`}><Icon.mail size={20} /></a>}
          <Link to={`/catalog/${t.id}?tab=quality`} className="flex flex-col items-center gap-1 rounded-lg text-inherit no-underline"
                title={dq ? `Checked ${ago(dq.checked_at)}` : undefined}>
            <span className="text-[11px] font-semibold text-muted">DQ score</span>
            <ScoreRing score={dq?.score} label={dqOn && checkable ? "No checks yet" : "Not measured"} />
            <span className="text-[11px] text-muted">{dq ? `checked ${ago(dq.checked_at)}` : dqOn && checkable ? "No checks yet" : "Not measured"}</span>
          </Link>
        </div>
      </div>
    </li>
  );
}

function Person({ label, people }: { label: string; people: PersonRef[] }) {
  return (
    <div className="flex min-w-0 gap-2">
      <dt className="w-[92px] shrink-0 text-muted">{label}</dt>
      <dd className="m-0 min-w-0 truncate font-medium text-slate-800">
        {people.length ? people.map(p => p.name).join(", ") : <span className="font-normal text-muted">Not assigned</span>}</dd>
    </div>
  );
}

/** "352 rows · 1.2 MB · data updated 3 h ago", amber once the data hasn't changed for a week. */
export function Freshness({ stats }: { stats: DqStats }) {
  const days = daysSince(stats.last_modified);
  const stale = days !== null && days >= STALE_DAYS;
  return (
    <div className="truncate text-xs text-muted">
      {stats.row_count !== null && <>{stats.row_count.toLocaleString()} rows · </>}
      {bytes(stats.size_bytes) && <>{bytes(stats.size_bytes)} · </>}
      {stats.last_modified
        ? <span className={stale ? "font-medium text-amber-900" : undefined}>{stale ? `no new data for ${days} days` : `data updated ${ago(stats.last_modified)}`}</span>
        : "last change unknown"}
    </div>
  );
}
