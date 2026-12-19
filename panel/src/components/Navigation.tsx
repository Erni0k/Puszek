import { NavLink } from "react-router";
import type { Level } from "../api/client";
import { routesFor, type PanelRoute } from "../routes";

export function Navigation({ routes, level }: { routes: readonly PanelRoute[]; level: Level }) {
  return (
    <nav className="nav" aria-label="Main">
      <ul>
        {routesFor(routes, level).map((route) => (
          <li key={route.path}>
            <NavLink to={`/${route.path}`}>{route.label}</NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}
