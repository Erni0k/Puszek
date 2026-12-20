import type { ComponentType } from "react";
import type { Level } from "./api/client";
import { hasLevel } from "./levels";
import { StatusPage } from "./pages/StatusPage";
import { ModulesPage } from "./pages/ModulesPage";
import { SettingsPage } from "./pages/SettingsPage";
import { CasesPage } from "./pages/CasesPage";
import { LogsPage } from "./pages/LogsPage";
import { StatsPage } from "./pages/StatsPage";
import { AnnouncementsPage } from "./pages/AnnouncementsPage";
import { EventsPage } from "./pages/EventsPage";

export interface PanelRoute {
  path: string;
  label: string;
  level: Level;
  Page: ComponentType;
}

/** Pages behind the login, in menu order. The first one is the start page. */
export const PANEL_ROUTES: readonly PanelRoute[] = [
  { path: "status", label: "Status", level: "moderator", Page: StatusPage },
  // Settings and modules
  { path: "settings", label: "Settings", level: "moderator", Page: SettingsPage },
  { path: "modules", label: "Modules", level: "moderator", Page: ModulesPage },
  // Cases, logs and statistics
  { path: "cases", label: "Cases", level: "moderator", Page: CasesPage },
  { path: "logs", label: "Logs", level: "moderator", Page: LogsPage },
  { path: "stats", label: "Statistics", level: "moderator", Page: StatsPage },
  // Events and announcements
  { path: "events", label: "Events", level: "moderator", Page: EventsPage },
  { path: "announcements", label: "Announcements", level: "admin", Page: AnnouncementsPage },
];

export function routesFor(routes: readonly PanelRoute[], level: Level): PanelRoute[] {
  return routes.filter((route) => hasLevel(level, route.level));
}
