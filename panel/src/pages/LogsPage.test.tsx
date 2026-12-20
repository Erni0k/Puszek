import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createApiClient } from "../api/client";
import { fakeFetch, jsonResponse } from "../test/fakes";
import { makeLogEvent } from "../test/moderation";
import { renderWithClient } from "../test/render";
import { LogsPage } from "./LogsPage";

function renderLogs(routes: Record<string, () => Response>) {
  const fetch = fakeFetch(routes);
  const client = createApiClient({ fetch, onUnauthorized: vi.fn(), onForbidden: vi.fn() });
  const view = renderWithClient(<LogsPage />, client);
  return { ...view, fetch };
}

const logPage = (items = [makeLogEvent()], channels = ["message_log", "member_log"]) => () =>
  jsonResponse({ items, total: items.length, page: 1, page_size: 50, channels });

describe("logs page", () => {
  it("shows events as text and only the channels the user can see", async () => {
    const { container } = renderLogs({
      "/api/logs?page=1&page_size=50": logPage([
        makeLogEvent({ content: '<img src=x onerror="alert(1)">' }),
      ]),
    });
    expect(await screen.findByText('<img src=x onerror="alert(1)">')).toBeTruthy();
    expect(container.querySelector("img")).toBeNull();
    const options = Array.from(
      (screen.getByLabelText("Log channel") as HTMLSelectElement).options,
    ).map((option) => option.textContent);
    expect(options).toEqual(["All", "Message log", "Member log"]);
  });

  it("sends the filters", async () => {
    const { fetch } = renderLogs({
      "/api/logs?page=1&page_size=50": logPage(),
      "/api/logs?log_channel=member_log&kind=member_join&text=hello&page=1&page_size=50": logPage(
        [],
      ),
    });
    await screen.findByText(/hello/);
    fireEvent.change(screen.getByLabelText("Log channel"), { target: { value: "member_log" } });
    fireEvent.change(screen.getByLabelText("Kind"), { target: { value: "member_join" } });
    fireEvent.change(screen.getByLabelText("Text"), { target: { value: "hello" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(await screen.findByText("No events found.")).toBeTruthy();
    expect(fetch).toHaveBeenLastCalledWith(
      "/api/logs?log_channel=member_log&kind=member_join&text=hello&page=1&page_size=50",
      expect.anything(),
    );
  });

  it("says when no log channel is visible", async () => {
    renderLogs({ "/api/logs?page=1&page_size=50": logPage([], []) });
    expect(await screen.findByText("You cannot see any log channel on Discord.")).toBeTruthy();
  });
});
