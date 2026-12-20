import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { AnnouncementList, AnnouncementPreview, ScheduledItem } from "../api/client";
import { jsonResponse } from "../test/fakes";
import { renderPage, sent } from "../test/pages";

const scheduledItem: ScheduledItem = {
  id: 4,
  channel_id: "300",
  role_id: null,
  title: "Later",
  content: "Soon",
  send_at: "2026-12-10T17:00:00Z",
  send_at_local: "2026-12-10 18:00",
  created_by: "1",
};

function makeList(overrides: Partial<AnnouncementList> = {}): AnnouncementList {
  return {
    timezone: "Europe/Warsaw",
    scheduled: [],
    channels: [{ id: "300", name: "news" }],
    roles: [{ id: "400", name: "Members" }],
    ...overrides,
  };
}

const preview: AnnouncementPreview = {
  channel_id: "300",
  channel_name: "news",
  role_id: "400",
  role_name: "Members",
  content: "<@&400>",
  embed_title: "Meeting \\*today\\*",
  embed_description: "<b>Come</b> to **room 204**",
  allowed_mentions: { everyone: false, users: false, roles: ["400"] },
  warning: null,
  send_at: null,
  send_at_local: null,
};

async function fillForm() {
  fireEvent.change(await screen.findByLabelText("Channel"), { target: { value: "300" } });
  fireEvent.change(screen.getByLabelText("Ping"), { target: { value: "400" } });
  fireEvent.change(screen.getByLabelText("Content"), { target: { value: "Hi" } });
}

describe("announcements page", () => {
  it("is for admins only", async () => {
    renderPage("/announcements", { "GET /api/announcements": () => jsonResponse(makeList()) });
    expect(await screen.findByText("You do not have access to this page.")).toBeTruthy();
  });

  it("previews the exact text as plain text, then posts", async () => {
    const { fetch, container } = renderPage(
      "/announcements",
      {
        "GET /api/announcements": () => jsonResponse(makeList()),
        "POST /api/announcements": (body) =>
          (body as { dry_run: boolean }).dry_run
            ? jsonResponse({ status: "preview", preview, message_url: null, scheduled: null })
            : jsonResponse(
                {
                  status: "posted",
                  preview,
                  message_url: "https://discord.com/channels/1/300/9",
                  scheduled: null,
                },
                201,
              ),
      },
      "admin",
    );
    await fillForm();
    expect(screen.getByText("Post at (Europe/Warsaw, empty: now)")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    expect(await screen.findByText("<@&400>")).toBeTruthy();
    expect(screen.getByText("Meeting \\*today\\*")).toBeTruthy();
    expect(screen.getByText("<b>Come</b> to **room 204**")).toBeTruthy();
    expect(screen.getByText(/Pings only @Members/)).toBeTruthy();
    expect(container.querySelector("b")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Post now" }));
    expect(await screen.findByRole("link", { name: "Open on Discord" })).toBeTruthy();
    const bodies = sent(fetch, "POST", "/api/announcements");
    expect(bodies.map((body) => body.dry_run)).toEqual([true, false]);
    expect(bodies[1]).toEqual({
      channel_id: "300",
      role_id: "400",
      title: null,
      content: "Hi",
      send_at: null,
      dry_run: false,
    });
  });

  it("drops the preview when the text changes", async () => {
    renderPage(
      "/announcements",
      {
        "GET /api/announcements": () => jsonResponse(makeList()),
        "POST /api/announcements": () =>
          jsonResponse({ status: "preview", preview, message_url: null, scheduled: null }),
      },
      "admin",
    );
    await fillForm();
    fireEvent.click(screen.getByRole("button", { name: "Preview" }));
    await screen.findByRole("button", { name: "Post now" });
    fireEvent.change(screen.getByLabelText("Content"), { target: { value: "Changed" } });
    expect(screen.queryByRole("button", { name: "Post now" })).toBeNull();
  });

  it("cancels a scheduled announcement", async () => {
    const { fetch } = renderPage(
      "/announcements",
      {
        "GET /api/announcements": () => jsonResponse(makeList({ scheduled: [scheduledItem] })),
        "DELETE /api/announcements/4": () => jsonResponse(scheduledItem),
      },
      "admin",
    );
    expect(await screen.findByText("2026-12-10 18:00")).toBeTruthy();
    expect(screen.getByRole("cell", { name: "#news" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await vi.waitFor(() => expect(sent(fetch, "DELETE", "/api/announcements/4")).toHaveLength(1));
  });
});
