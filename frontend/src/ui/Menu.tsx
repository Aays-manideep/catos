import { useEffect, useId, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type ReactNode } from "react";
import { Icon } from "./Icons";
import { usePopover } from "./popover";

// The "…" button with a short list of actions (ARIA menu button pattern):
// Enter/Space/Arrow Down opens on the first item, Arrow Up on the last; arrows, Home and End move;
// Escape closes and returns to the button; Tab or a click elsewhere closes.
export interface MenuItem { label: string; onSelect: () => void; danger?: boolean; disabled?: boolean }

export function Menu({ label, items }: { label: string; items: MenuItem[] }) {
  const [open, setOpen] = useState<false | "first" | "last">(false);
  const button = useRef<HTMLButtonElement>(null);
  const list = useRef<HTMLDivElement>(null);
  const id = useId();
  usePopover(!!open, () => setOpen(false), button, list);
  const all = () => [...(list.current?.querySelectorAll<HTMLElement>("[role=menuitem]") ?? [])];
  useEffect(() => { if (open) (open === "last" ? all().at(-1) : all()[0])?.focus(); }, [open]);

  const onButtonKey = (e: ReactKeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setOpen("first"); }
    if (e.key === "ArrowUp") { e.preventDefault(); setOpen("last"); }
  };
  const onListKey = (e: ReactKeyboardEvent) => {
    const items = all(), i = items.indexOf(document.activeElement as HTMLElement);
    const go = (n: number) => { e.preventDefault(); items[(n + items.length) % items.length]?.focus(); };
    if (e.key === "ArrowDown") go(i + 1);
    else if (e.key === "ArrowUp") go(i - 1);
    else if (e.key === "Home") go(0);
    else if (e.key === "End") go(items.length - 1);
    else if (e.key === "Tab") setOpen(false);
  };
  const choose = (it: MenuItem) => { if (it.disabled) return; setOpen(false); button.current?.focus(); it.onSelect(); };

  return (
    <div className="relative inline-block" onClick={e => e.stopPropagation()}>
      <button ref={button} type="button" id={`${id}-b`} className="icon-btn h-9 w-9 rounded-lg" aria-label={label}
              aria-haspopup="menu" aria-expanded={!!open} aria-controls={open ? `${id}-m` : undefined}
              onClick={() => setOpen(o => (o ? false : "first"))} onKeyDown={onButtonKey}>
        <Icon.more />
      </button>
      {open && (
        <div ref={list} id={`${id}-m`} role="menu" aria-labelledby={`${id}-b`} onKeyDown={onListKey}
             className="absolute menu-pop right-0 z-30 min-w-[190px] rounded-xl border border-slate-200 bg-white p-1.5 text-left shadow-xl">
          {items.map(it => (
            <button key={it.label} type="button" role="menuitem" tabIndex={-1} aria-disabled={it.disabled || undefined}
                    onClick={() => choose(it)}
                    className={`block min-h-9 w-full rounded-lg border-0 bg-transparent px-3 py-2 text-left text-[13px] font-medium focus-visible:bg-slate-100 ${it.disabled ? "cursor-not-allowed text-slate-500" : `cursor-pointer hover:bg-slate-100 ${it.danger ? "text-red-700" : "text-slate-800"}`}`}>
              {it.label}</button>
          ))}
        </div>
      )}
    </div>
  );
}

/** Small info box (blue), as in the design's Key Vault note. */
export const InfoBox = ({ icon, children }: { icon?: ReactNode; children: ReactNode }) => (
  <div className="flex gap-3 rounded-xl border border-sky-200 bg-sky-50 px-3.5 py-3 text-[13px] leading-normal text-sky-950">
    <span className="mt-px shrink-0">{icon ?? <Icon.lock size={18} />}</span><div>{children}</div>
  </div>
);
