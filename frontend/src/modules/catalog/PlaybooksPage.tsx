import { Link, useLocation } from "react-router";
import { useSession } from "../../app/session";
import { PageHeader } from "../../ui/bits";
import { Icon } from "../../ui/Icons";
import { PLAYBOOKS, type Playbook } from "./playbooks";

function usePlaybooks(): Playbook[] {
  const { allowed } = useSession();
  return PLAYBOOKS.filter(p => !p.perm || allowed(p.perm));
}

/** All playbooks this person can use, as cards. */
export function PlaybooksPage() {
  const list = usePlaybooks();
  return (
    <>
      <PageHeader title="Playbooks" hint="Step-by-step guides for the jobs people do in CatOS. You see the ones your role can do." />
      <ul className="grid grid-cards m-0 list-none gap-4 p-0">
        {list.map(p => {
          const I = Icon[p.icon];
          return (
            <li key={p.slug} className="card flex flex-col gap-3 p-5">
              <div className="flex items-start gap-3">
                <div className="grid h-[42px] w-[42px] shrink-0 place-items-center rounded-[11px] bg-brand-soft text-brand"><I size={20} /></div>
                <div className="min-w-0 flex-1">
                  <h2 className="m-0 text-base font-semibold"><Link to={`/playbooks/${p.slug}`} className="hit">{p.title}</Link></h2>
                  <div className="mt-0.5 text-xs text-muted">{p.who}</div>
                </div>
              </div>
              <p className="m-0 text-[13px] leading-relaxed text-slate-700">{p.summary}</p>
              <div className="mt-auto border-t border-slate-100 pt-3 text-xs text-muted">{p.steps.length} steps · about {p.minutes} min</div>
            </li>
          );
        })}
      </ul>
    </>
  );
}

/** One playbook: its steps in order (a real sequence, so they're numbered), each linking to where it happens. */
export function PlaybookPage() {
  const slug = useLocation().pathname.split("/").pop();
  const p = usePlaybooks().find(x => x.slug === slug);
  if (!p) return (
    <div className="card p-8 text-center">
      <h1 className="m-0 text-xl font-semibold">Playbook not found</h1>
      <p className="hint">It may be for a role you don't have. <Link to="/playbooks" className="hit">See all playbooks</Link></p>
    </div>
  );
  return (
    <>
      <nav aria-label="Breadcrumb" className="flex gap-1.5 text-[13px] text-muted">
        <Link to="/playbooks" className="hit text-muted">Playbooks</Link><span aria-hidden="true">/</span><span className="font-medium text-slate-900">{p.title}</span>
      </nav>
      <PageHeader title={p.title} hint={`${p.summary} For ${p.who.toLowerCase()}, about ${p.minutes} minutes.`} />
      <ol className="m-0 flex max-w-[760px] list-none flex-col gap-0 p-0">
        {p.steps.map((s, i) => (
          <li key={s.title} className="relative flex gap-4 pb-6 last:pb-0">
            {i < p.steps.length - 1 && <span aria-hidden="true" className="absolute top-9 bottom-0 left-[17px] w-0.5 bg-line" />}
            <span aria-hidden="true" className="font-brand relative grid h-9 w-9 shrink-0 place-items-center rounded-full bg-[#1B222D] text-sm font-bold text-accent">{i + 1}</span>
            <div className="card min-w-0 flex-1 p-5">
              <h2 className="m-0 text-[15px] font-semibold"><span className="sr-only">Step {i + 1}: </span>{s.title}</h2>
              <p className="mt-1.5 mb-0 text-[13.5px] leading-relaxed text-slate-700">{s.body}</p>
              {s.to && <Link to={s.to[0]} className="hit mt-3 inline-flex items-center gap-1.5 text-[13px] font-semibold">Open {s.to[1]}</Link>}
            </div>
          </li>
        ))}
      </ol>
      {p.tips && (
        <aside aria-labelledby="tips-h" className="max-w-[760px] rounded-xl border border-sky-200 bg-sky-50 px-5 py-4">
          <h2 id="tips-h" className="m-0 text-sm font-semibold text-sky-900">Good to know</h2>
          <ul className="mt-2 mb-0 flex flex-col gap-1.5 pl-5 text-[13px] leading-relaxed text-sky-900">{p.tips.map(t => <li key={t}>{t}</li>)}</ul>
        </aside>
      )}
    </>
  );
}
