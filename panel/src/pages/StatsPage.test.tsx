import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createApiClient } from "../api/client";
import { fakeFetch, jsonResponse } from "../test/fakes";
import { makeStats } from "../test/moderation";
import { renderWithClient } from "../test/render";
import { StatsPage } from "./StatsPage";

function renderStats(routes: Record<string, () => Response>) {
  const fetch = fakeFetch(routes);
  const client = createApiClient({ fetch, onUnauthorized: vi.fn(), onForbidden: vi.fn() });
  const view = renderWithClient(<StatsPage />, client);
  return { ...view, fetch };
}

describe("stats page", () => {
  it("shows the totals and draws the charts", async () => {
    const { container } = renderStats({ "/api/stats?days=30": () => jsonResponse(makeStats()) });
    expect(await screen.findByText("Sign-ups")).toBeTruthy();
    expect(screen.getByText("Sign-ups").nextSibling?.textContent).toBe("15");
    expect(screen.getByText("Cases").nextSibling?.textContent).toBe("4");
    expect(screen.getByRole("img", { name: "Cases by type" })).toBeTruthy();
    const titles = Array.from(container.querySelectorAll("rect title")).map((t) => t.textContent);
    expect(titles).toContain("Warning: 3");
    expect(titles).toContain("Ban: 1");
    expect(titles.filter((title) => title?.includes("Joins: 7"))).toHaveLength(1);
  });

  it("loads another period", async () => {
    const { fetch } = renderStats({
      "/api/stats?days=30": () => jsonResponse(makeStats()),
      "/api/stats?days=7": () => jsonResponse(makeStats({ days: 7, joins: 99 })),
    });
    await screen.findByText("Sign-ups");
    fireEvent.change(screen.getByLabelText("Period"), { target: { value: "7" } });
    expect(await screen.findByText("99")).toBeTruthy();
    expect(fetch).toHaveBeenLastCalledWith("/api/stats?days=7", expect.anything());
  });

  it("says when there are no cases", async () => {
    renderStats({ "/api/stats?days=30": () => jsonResponse(makeStats({ cases: {} })) });
    expect(await screen.findByText("No data.")).toBeTruthy();
  });
});
