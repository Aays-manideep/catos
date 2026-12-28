import type { ReactNode } from "react";
import type { Permission } from "../lib/types";
import { catalogModule } from "../modules/catalog";
import { onboardingModule } from "../modules/onboarding";
import { adminModule } from "../modules/admin";
import { soonModule } from "../modules/soon";
import { dqModule } from "../modules/dq";

// The frontend is split like the backend (app/<module> on the server). Each module lists its pages.
// A page shows when the server has its module on (MODULES in the backend .env) and the person has `perm`.
export interface Page {
  path: string;                 // URL. Can hold a parameter, e.g. "/catalog/:id"
  title: string;                // breadcrumb / heading
  element: ReactNode;
  nav?: { label: string; icon: ReactNode; section: "discover" | "admin"; order: number };
  // A tab of the Admin portal (/admin/...), instead of a sidebar link. `everyone`: the page is open to all
  // (Services, read-only); it doesn't by itself give someone the Admin portal.
  tab?: { label: string; order: number; everyone?: boolean };
  activeFor?: string;           // highlight this page's sidebar link for other URLs too, e.g. "/catalog/"
  perm?: Permission;
  soon?: boolean;               // planned feature: always listed, marked "Soon"
  replacedBy?: string;          // a "Soon" page that steps aside when this module is on (it brings the real page)
  bare?: boolean;               // full screen, without the top bar and sidebar (Home, like a search engine's front page)
  wide?: boolean;               // uses the whole width (column views, big tables) instead of the reading width
}
export interface AppModule { name: string; alwaysOn?: boolean; pages: Page[] }

export const MODULES: AppModule[] = [catalogModule, onboardingModule, adminModule, dqModule, soonModule];
