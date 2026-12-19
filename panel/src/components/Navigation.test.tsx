import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import type { PanelRoute } from "../routes";
import { Navigation } from "./Navigation";

const Empty = () => null;

const ROUTES: PanelRoute[] = [
  { path: "status", label: "Status", level: "moderator", Page: Empty },
  { path: "settings", label: "Settings", level: "admin", Page: Empty },
];

function renderNav(level: "moderator" | "admin") {
  render(
    <MemoryRouter>
      <Navigation routes={ROUTES} level={level} />
    </MemoryRouter>,
  );
  return screen.getAllByRole("link").map((link) => link.textContent);
}

describe("navigation", () => {
  it("shows moderators only the moderator pages", () => {
    expect(renderNav("moderator")).toEqual(["Status"]);
  });

  it("shows admins every page", () => {
    expect(renderNav("admin")).toEqual(["Status", "Settings"]);
  });
});
