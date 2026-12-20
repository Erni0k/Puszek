import type { ComponentType } from "react";
import type { Level } from "./api/client";
import { hasLevel } from "./levels";
import { StatusPage } from "./pages/StatusPage";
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
  // Events and announcements
  { path: "events", label: "Events", level: "moderator", Page: EventsPage },
  { path: "announcements", label: "Announcements", level: "admin", Page: AnnouncementsPage },
];

export function routesFor(routes: readonly PanelRoute[], level: Level): PanelRoute[] {
  return routes.filter((route) => hasLevel(level, route.level));
}
