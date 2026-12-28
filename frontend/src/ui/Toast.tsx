import { createPortal } from "react-dom";
import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";

// One message at a time, bottom right. toast("Saved.") or toast(error.message, true).
// Lives next to the app (portal) so it is still announced while a drawer makes the app inert.
// Good news is announced politely (role=status); errors interrupt (role=alert) and stay up longer.
type ToastFn = (message: string, bad?: boolean) => void;
const ToastContext = createContext<ToastFn>(() => {});
export const useToast = () => useContext(ToastContext);

export function ToastProvider({ children }: { children: ReactNode }) {
  const [msg, setMsg] = useState({ text: "", bad: false, show: false });
  const timer = useRef<number | undefined>(undefined);
  const toast = useCallback<ToastFn>((text, bad = false) => {
    setMsg({ text, bad, show: true });
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setMsg(m => ({ ...m, show: false })), bad ? 8000 : 4000);
  }, []);
  return (
    <ToastContext.Provider value={toast}>
      {children}
      {createPortal(
        <>
          <div className={`toast${msg.show && !msg.bad ? " show" : ""}`} role="status">{msg.bad ? "" : msg.text}</div>
          <div className={`toast bad${msg.show && msg.bad ? " show" : ""}`} role="alert">{msg.bad ? msg.text : ""}</div>
        </>,
        document.body,
      )}
    </ToastContext.Provider>
  );
}

/** The message of anything thrown (ApiError, network error...). */
export const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));
