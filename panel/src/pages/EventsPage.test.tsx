import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { EventItem, EventList } from "../api/client";
import { jsonResponse } from "../test/fakes";
import { renderPage, sent } from "../test/pages";

const HTML_TITLE = '<img src=x onerror="alert(1)"><b>Party</b>';

function makeEvent(overrides: Partial<EventItem> = {}): EventItem {
  return {
    id: 7,
    title: "Workshop",
    description: "Intro",
    location: "Room 204",
    voice_channel_id: null,
    channel_id: "300",
    start_at: "2026-12-10T17:00:00Z",
    end_at: "2026-12-10T19:00:00Z",
    start_local: "2026-12-10 18:00",
    end_local: "2026-12-10 20:00",
    weekly: false,
    status: "scheduled",
    signups: 3,
    message_url: "https://discord.com/channels/1/300/777",
    ...overrides,
  };
}

function makeList(overrides: Partial<EventList> = {}): EventList {
  return {
    timezone: "Europe/Warsaw",
    events: [makeEvent()],
    channels: [{ id: "300", name: "news" }],
    voice_channels: [{ id: "301", name: "Lounge" }],
    ...overrides,
  };
}

describe("events page", () => {
  it("lists events in the bot's zone and shows titles as text", async () => {
    const { container } = renderPage("/events", {
      "GET /api/events": () =>
        jsonResponse(makeList({ events: [makeEvent({ title: HTML_TITLE })] })),
    });
    expect(await screen.findByText("When (Europe/Warsaw)")).toBeTruthy();
    expect(screen.getByText("2026-12-10 18:00 – 2026-12-10 20:00")).toBeTruthy();
    expect(screen.getByText(/<b>Party<\/b>/)).toBeTruthy();
    expect(container.querySelector("b")).toBeNull();
    expect(screen.getByText("Start (Europe/Warsaw)")).toBeTruthy();
    // Moderators cannot export attendance.
    expect(screen.queryByRole("button", { name: "Attendance" })).toBeNull();
  });

  it("does not link to other sites", async () => {
    renderPage("/events", {
      "GET /api/events": () =>
        jsonResponse(makeList({ events: [makeEvent({ message_url: "https://evil.example/" })] })),
    });
    await screen.findByText(/Workshop/);
    expect(screen.queryByRole("link", { name: "Message" })).toBeNull();
  });

  it("creates an event from local times", async () => {
    const { fetch } = renderPage("/events", {
      "GET /api/events": () => jsonResponse(makeList()),
      "POST /api/events": () => jsonResponse(makeEvent({ id: 8 }), 201),
    });
    fireEvent.change(await screen.findByLabelText("Title"), { target: { value: "Meetup" } });
    fireEvent.change(screen.getByLabelText("Description"), { target: { value: "Pizza" } });
    fireEvent.change(screen.getByLabelText("Start (Europe/Warsaw)"), {
      target: { value: "2026-12-10T18:00" },
    });
    fireEvent.change(screen.getByLabelText("End (Europe/Warsaw)"), {
      target: { value: "2026-12-10T20:00" },
    });
    fireEvent.change(screen.getByLabelText("Place", { selector: "input:not([type])" }), {
      target: { value: "Room 1" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Create event" }));
    expect(await screen.findByText("Event #8 created for 2026-12-10 18:00.")).toBeTruthy();
    expect(sent(fetch, "POST", "/api/events")).toEqual([
      {
        title: "Meetup",
        description: "Pizza",
        start: "2026-12-10T18:00",
        end: "2026-12-10T20:00",
        location: "Room 1",
        voice_channel_id: null,
        channel_id: null,
        weekly: false,
      },
    ]);
  });

  it("shows the error the bot sends", async () => {
    renderPage("/events", {
      "GET /api/events": () => jsonResponse(makeList()),
      "POST /api/events": () =>
        jsonResponse({ error: "The start must be in the future.", error_id: null }, 400),
    });
    const form = (await screen.findByLabelText("Title")).closest("form") as HTMLFormElement;
    fireEvent.submit(form);
    expect(await screen.findByText("The start must be in the future.")).toBeTruthy();
  });

  it("cancels only after a confirmation", async () => {
    const { fetch } = renderPage("/events", {
      "GET /api/events": () => jsonResponse(makeList()),
      "DELETE /api/events/7": () =>
        jsonResponse({ event: makeEvent({ status: "cancelled" }), notified: 3 }),
    });
    fireEvent.click(await screen.findByRole("button", { name: "Cancel event" }));
    expect(sent(fetch, "DELETE", "/api/events/7")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Confirm cancel" }));
    await vi.waitFor(() => expect(sent(fetch, "DELETE", "/api/events/7")).toHaveLength(1));
  });

  it("shows attendance to admins with a CSV link", async () => {
    renderPage(
      "/events",
      {
        "GET /api/events": () => jsonResponse(makeList()),
        "GET /api/events/7/attendance": () =>
          jsonResponse({
            timezone: "Europe/Warsaw",
            event: makeEvent(),
            rows: [
              {
                user_id: "5",
                name: "=HYPERLINK(1)",
                signed_up: false,
                checked_in: true,
                checked_in_at: "2026-12-10 18:00",
              },
            ],
          }),
      },
      "admin",
    );
    fireEvent.click(await screen.findByRole("button", { name: "Attendance" }));
    const cell = await screen.findByText("=HYPERLINK(1)");
    const row = within(cell.closest("tr") as HTMLElement);
    expect(row.getByText("2026-12-10 18:00")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Download CSV" }).getAttribute("href")).toBe(
      "/api/events/7/attendance?format=csv",
    );
  });
});
