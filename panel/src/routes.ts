import type { ComponentType } from "react";
import type { Level } from "./api/client";
import { hasLevel } from "./levels";
import { StatusPage } from "./pages/StatusPage";
import { CasesPage } from "./pages/CasesPage";
import { LogsPage } from "./pages/LogsPage";
import { StatsPage } from "./pages/StatsPage";

export interface PanelRoute {
  path: string;
  label: string;
  level: Level;
  Page: ComponentType;
}

/** Pages behind the login, in menu order. The first one is the start page. */
export const PANEL_ROUTES: readonly PanelRoute[] = [
  { path: "status", label: "Status", level: "moderator", Page: StatusPage },
  // Cases, logs and statistics
  { path: "cases", label: "Cases", level: "moderator", Page: CasesPage },
  { path: "logs", label: "Logs", level: "moderator", Page: LogsPage },
  { path: "stats", label: "Statistics", level: "moderator", Page: StatsPage },
];

export function routesFor(routes: readonly PanelRoute[], level: Level): PanelRoute[] {
  return routes.filter((route) => hasLevel(level, route.level));
}
