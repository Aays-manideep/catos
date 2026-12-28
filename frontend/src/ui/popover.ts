import { useEffect, useRef, type RefObject } from "react";

/** Shared behaviour for anything that pops open from a button (account panel, "…" menus):
 *  - a click outside closes it
 *  - Escape closes it and puts focus back on the button
 *  - tabbing out of it closes it (so it never sits open behind the keyboard user) */
export function usePopover(open: boolean, onClose: () => void, trigger: RefObject<HTMLElement | null>, panel: RefObject<HTMLElement | null>) {
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    if (!open) return;
    const inside = (n: EventTarget | null) => !!n && (panel.current?.contains(n as Node) || trigger.current?.contains(n as Node));
    const onDown = (e: PointerEvent) => { if (!inside(e.target)) close.current(); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); close.current(); trigger.current?.focus(); } };
    const onFocus = (e: FocusEvent) => { if (!inside(e.target)) close.current(); };
    document.addEventListener("pointerdown", onDown);
    document.addEventListener("keydown", onKey, true);   // capture: runs before a drawer's Escape
    document.addEventListener("focusin", onFocus);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      document.removeEventListener("keydown", onKey, true);
      document.removeEventListener("focusin", onFocus);
    };
  }, [open, trigger, panel]);
}
