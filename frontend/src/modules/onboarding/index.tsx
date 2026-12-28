import { Navigate, useLocation } from "react-router";
import type { AppModule } from "../../app/modules";
import { ServicesPage } from "./ServicesPage";
import { SourcesPage } from "./SourcesPage";

// Onboarding = connecting data: connectors (sources), schedules, scans and review (app/onboarding on the server).
// These pages are tabs of the Admin portal.
export const onboardingModule: AppModule = {
  name: "onboarding",
  pages: [
    // Connectors holds sources, their scans and the available connectors, as in the CatOS design. Anyone who
    // reviews scans can open it (stewards see their products' scans); only sources.manage can add or change sources.
    // Services is read-only and open to everyone (it's also in the account menu).
    { path: "/admin/connectors", title: "Connectors", element: <SourcesPage />, perm: "scans.verify", tab: { label: "Connectors", order: 1 } },
    { path: "/admin/scans", title: "Scans", element: <ToConnectors />, perm: "scans.verify" },   // old links
    { path: "/admin/services", title: "Services", element: <ServicesPage />, tab: { label: "Services", order: 3, everyone: true } },
  ],
};

/** /admin/scans moved into Connectors: keep old links (and ?scan=12) working. */
function ToConnectors() {
  return <Navigate to={`/admin/connectors${useLocation().search}`} replace />;
}
