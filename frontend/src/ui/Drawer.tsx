import { useEffect, useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { Icon } from "./Icons";

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type=hidden]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
let openDrawers = 0;     // the page behind is inert while any drawer is open
const setPageInert = (on: boolean) => { const root = document.getElementById("root"); if (root) root.inert = on; };

// The panel that slides in from the right (the design's "Add a source"). A modal dialog: it renders
// next to the app (portal), the app behind is inert, Tab stays inside, Escape or a click on the dimmed
// page closes it, and focus goes back to whatever opened it. `top` sits under the title (e.g. the step indicator); `foot` is the button bar.
// `center` shows the same dialog as a pop-up in the middle of the screen instead of a side panel.
export function Drawer({ open, onClose, title, sub, top, foot, width = 580, center = false, children }: {
  open: boolean; onClose: () => void; title: string; sub?: ReactNode; top?: ReactNode; foot?: ReactNode;
  width?: number; center?: boolean; children: ReactNode;
}) {
  const panel = useRef<HTMLElement>(null);
  const id = useId();
  const close = useRef(onClose);      // latest onClose, without re-running the effect below
  close.current = onClose;
  useEffect(() => {
    if (!open) return;
    const opener = document.activeElement as HTMLElement | null;
    const t = window.setTimeout(() =>
      panel.current?.querySelector<HTMLElement>("input:not([disabled]):not([type=hidden]), select, textarea, [data-autofocus]")?.focus()
      ?? panel.current?.querySelector<HTMLElement>("[data-close]")?.focus(), 60);
    if (openDrawers++ === 0) setPageInert(true);
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !e.defaultPrevented) close.current();
      if (e.key !== "Tab" || !panel.current) return;
      const items = [...panel.current.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(el => el.offsetParent !== null);
      if (!items.length) return;
      const first = items[0], last = items[items.length - 1], at = document.activeElement;
      if (e.shiftKey && (at === first || !panel.current.contains(at))) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && (at === last || !panel.current.contains(at))) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      window.clearTimeout(t); document.removeEventListener("keydown", onKey);
      if (--openDrawers === 0) setPageInert(false);
      opener?.focus?.();
    };
  }, [open]);

  return createPortal(
    <div className={`fixed inset-0 z-50 ${open ? "" : "pointer-events-none"}`} aria-hidden={!open}>
      <div onClick={onClose} aria-hidden="true" className={`absolute inset-0 bg-slate-900/40 transition-opacity duration-200 ${open ? "opacity-100" : "opacity-0"}`} />
      <section ref={panel} role="dialog" aria-modal="true" aria-labelledby={`${id}-t`} aria-describedby={sub ? `${id}-s` : undefined} style={{ width: `min(${width}px, 100%)` }}
               className={center
                 ? `drawer-shadow dialog-center absolute top-1/2 left-1/2 flex -translate-x-1/2 flex-col overflow-hidden rounded-2xl bg-white transition dialog-motion max-sm:max-h-[100dvh] max-sm:rounded-none ${open ? "-translate-y-1/2 scale-100 opacity-100" : "invisible -translate-y-[48%] scale-[.98] opacity-0"}`
                 : `drawer-shadow absolute inset-y-0 right-0 flex flex-col bg-white transition-transform drawer-motion ${open ? "translate-x-0" : "invisible translate-x-full"}`}>
        <div className="border-b border-slate-100 px-[26px] pb-[18px] pt-[22px]">
          <div className="flex items-start justify-between gap-4">
            <div className="min-w-0">
              <h2 id={`${id}-t`} className="m-0 text-xl font-semibold">{title}</h2>
              {sub && <p id={`${id}-s`} className="hint mt-1 mb-0">{sub}</p>}
            </div>
            <button type="button" className="icon-btn shrink-0" aria-label={`Close ${title}`} data-close onClick={onClose}><Icon.close size={16} /></button>
          </div>
          {top}
        </div>
        <div className="flex flex-1 flex-col gap-[18px] overflow-y-auto px-[26px] py-[22px]">{open && children}</div>
        {foot && <div className="flex items-center gap-2.5 border-t border-slate-100 bg-slate-50 px-[26px] py-4">{foot}</div>}
      </section>
    </div>,
    document.body,
  );
}
