import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter, Route, Routes } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import "@fontsource-variable/inter";
import "@fontsource-variable/bricolage-grotesque";
import { Layout } from "./app/Layout";
import { MODULES } from "./app/modules";
import { SessionProvider } from "./app/session";
import { ApiError } from "./lib/api";
import { ToastProvider } from "./ui/Toast";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5000,
      refetchOnWindowFocus: true,
      // "not allowed" / "not found" won't change by asking again; only retry server and network errors
      retry: (count, error) => !(error instanceof ApiError && error.status < 500) && count < 2,
    },
  },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <ToastProvider>
        <BrowserRouter>
          <SessionProvider>
            <Routes>
              <Route element={<Layout />}>
                {MODULES.flatMap(m => m.pages).map(p => <Route key={p.path} path={p.path} element={p.element} />)}
                <Route path="*" element={null} />
              </Route>
            </Routes>
          </SessionProvider>
        </BrowserRouter>
      </ToastProvider>
    </QueryClientProvider>
  </StrictMode>,
);
