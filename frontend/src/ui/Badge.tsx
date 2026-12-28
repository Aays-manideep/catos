import type { Badge } from "../lib/types";
import { Icon } from "./Icons";

/**
 * Certified = the right table to use (green seal). Deprecated = don't build on it (amber warning).
 * The words are always there next to the icon, so the meaning never depends on colour alone.
 */
export function TableBadge({ badge, note, small = false }: { badge: Badge | null; note?: string | null; small?: boolean }) {
  if (!badge) return null;
  const certified = badge === "certified";
  return (
    <span title={note || undefined}
          className={`inline-flex shrink-0 items-center gap-1 rounded-full font-semibold ${small ? "px-2 py-0.5 text-[11.5px]" : "px-2.5 py-1 text-xs"} ${certified
            ? "bg-green-100 text-green-900 ring-1 ring-green-700/25" : "bg-amber-100 text-amber-900 ring-1 ring-amber-700/30"}`}>
      {certified ? <Icon.seal size={small ? 13 : 15} /> : <Icon.warn size={small ? 13 : 15} />}
      {certified ? "Certified" : "Deprecated"}
    </span>
  );
}

/** CatOS tags as small chips. */
export function Labels({ labels, max = 99 }: { labels: string[]; max?: number }) {
  if (!labels.length) return null;
  const shown = labels.slice(0, max);
  return (
    <ul className="m-0 flex list-none flex-wrap gap-1.5 p-0" aria-label="Tags">
      {shown.map(l => <li key={l} className="tag bg-indigo-50 font-medium text-indigo-900">{l}</li>)}
      {labels.length > shown.length && <li className="text-xs text-muted self-center">+{labels.length - shown.length} more</li>}
    </ul>
  );
}
