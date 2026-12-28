// Every call to the backend goes through api(). Paths start with /api:
//   laptop: Vite forwards /api to FastAPI on :8000      Azure: Static Web Apps forwards /api to App Service
import { remember } from "./storage";

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

// Laptop testing only: who the "Switch person" menu picked. Azure ignores this header.
export const ACTING_AS_KEY = "mc.actingAs";
export const actingAs = () => remember.get<string>(ACTING_AS_KEY, "");

type Body = Record<string, unknown> | unknown[];

export async function api<T>(path: string, opts: { method?: string; body?: Body } = {}): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const who = actingAs();
  if (who) headers["X-Dev-User"] = who;
  const res = await fetch(path, {
    method: opts.method ?? "GET",
    headers,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
    credentials: "same-origin",
  });
  if (res.status === 204) return null as T;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = (data as { detail?: unknown }).detail;
    const message = typeof detail === "string" ? detail
      : Array.isArray(detail) && detail[0]?.msg ? String(detail[0].msg)
      : `Request failed (${res.status})`;
    throw new ApiError(res.status, message);
  }
  return data as T;
}

export const post = <T>(path: string, body?: Body) => api<T>(path, { method: "POST", body });
export const patch = <T>(path: string, body: Body) => api<T>(path, { method: "PATCH", body });
export const put = <T>(path: string, body: Body) => api<T>(path, { method: "PUT", body });
export const del = (path: string) => api<null>(path, { method: "DELETE" });
