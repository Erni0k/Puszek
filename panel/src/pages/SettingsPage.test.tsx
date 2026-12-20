import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createApiClient, type Setting } from "../api/client";
import { SessionProvider } from "../api/context";
import { jsonResponse, makeMe } from "../test/fakes";
import { renderWithClient } from "../test/render";
import { SettingsPage } from "./SettingsPage";

const HTML_NAME = '<img src=x onerror="alert(1)"><b>Mallory</b>';

function makeSetting(overrides: Partial<Setting>): Setting {
  return {
    key: "thresholds.spam_message_count",
    section: "thresholds",
    type: "int",
    description: "Messages that count as spam",
    value: 5,
    default: 5,
    changed: false,
    nullable: false,
    minimum: 1,
    maximum: 100,
    max_length: 1000,
    ...overrides,
  };
}

const SETTINGS = [
  makeSetting({}),
  makeSetting({
    key: "channels.mod_log",
    section: "channels",
    type: "channel",
    description: "Moderation log",
    value: "111111111111111111",
    default: null,
    changed: true,
    nullable: true,
  }),
  makeSetting({
    key: "roles.member",
    section: "roles",
    type: "role",
    description: "Member role",
    value: null,
    default: null,
    nullable: true,
  }),
  makeSetting({
    key: "messages.welcome",
    section: "messages",
    type: "text",
    description: "Welcome message",
    value: "Hi!",
    default: "Hi!",
  }),
];

type Answer = (body: unknown) => Response;

function setup(level: "moderator" | "admin", answers: Record<string, Answer> = {}) {
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input)}`;
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
    const answer = answers[key];
    if (answer) return answer(body);
    if (key === "GET /api/settings") return jsonResponse({ settings: SETTINGS });
    if (key === "GET /api/guild/channels") {
      return jsonResponse({
        channels: [
          { id: "111111111111111111", name: "mod-log", category: "Staff", bot_can_post: true },
          { id: "222222222222222222", name: "read-only", category: null, bot_can_post: false },
        ],
      });
    }
    if (key === "GET /api/guild/roles") {
      return jsonResponse({
        roles: [
          { id: "333333333333333333", name: HTML_NAME, color: null, problem: null },
          { id: "444444444444444444", name: "Board", color: null, problem: "Reserved for staff." },
        ],
      });
    }
    return jsonResponse({ error: "Not found.", error_id: null }, 404);
  });
  const client = createApiClient({
    fetch: fetchMock,
    onUnauthorized: vi.fn(),
    onForbidden: vi.fn(),
  });
  const view = renderWithClient(
    <SessionProvider me={makeMe({ level })}>
      <SettingsPage />
    </SessionProvider>,
    client,
  );
  return { ...view, fetch: fetchMock };
}

const form = (key: string) => screen.getByRole("form", { name: key });

describe("settings page", () => {
  it("groups settings by section with a field for each type", async () => {
    setup("admin");
    expect(await screen.findByRole("heading", { name: "Thresholds" })).toBeTruthy();
    for (const name of ["Channels", "Roles", "Messages"]) {
      expect(screen.getByRole("heading", { name })).toBeTruthy();
    }
    expect(within(form("thresholds.spam_message_count")).getByRole("spinbutton")).toBeTruthy();
    expect(within(form("messages.welcome")).getByRole("textbox")).toBeTruthy();
    const channel = within(form("channels.mod_log")).getByRole("combobox") as HTMLSelectElement;
    expect(channel.value).toBe("111111111111111111");
    const readOnly = within(channel).getByRole("option", {
      name: /read-only/,
    }) as HTMLOptionElement;
    expect(readOnly.disabled).toBe(true);
    const board = within(form("roles.member")).getByRole("option", { name: /Board/ });
    expect((board as HTMLOptionElement).disabled).toBe(true);
  });

  it("shows role names that contain HTML as text", async () => {
    const { container } = setup("admin");
    await screen.findByRole("heading", { name: "Roles" });
    expect(screen.getByRole("option", { name: `@${HTML_NAME}` })).toBeTruthy();
    expect(container.querySelector("b")).toBeNull();
    expect(container.querySelector('img[src="x"]')).toBeNull();
  });

  it("saves a number with the value it was based on", async () => {
    const put = vi.fn<Answer>(() => jsonResponse(makeSetting({ value: 7, changed: true })));
    setup("admin", { "PUT /api/settings/thresholds.spam_message_count": put });
    const field = await screen.findByRole("spinbutton");
    fireEvent.change(field, { target: { value: "7" } });
    fireEvent.click(
      within(form("thresholds.spam_message_count")).getByRole("button", { name: "Save" }),
    );
    expect(await screen.findByText("Saved.")).toBeTruthy();
    expect(put).toHaveBeenCalledWith({ value: 7, previous: 5 });
    expect(within(form("thresholds.spam_message_count")).getByText("changed")).toBeTruthy();
  });

  it("clears a channel and resets to the default", async () => {
    const put = vi.fn<Answer>(() => jsonResponse(SETTINGS[1]));
    const del = vi.fn<Answer>(() => jsonResponse({ ...SETTINGS[1], value: null, changed: false }));
    setup("admin", {
      "PUT /api/settings/channels.mod_log": put,
      "DELETE /api/settings/channels.mod_log": del,
    });
    await screen.findByRole("heading", { name: "Channels" });
    const scope = within(form("channels.mod_log"));
    fireEvent.change(scope.getByRole("combobox"), { target: { value: "" } });
    fireEvent.click(scope.getByRole("button", { name: "Save" }));
    await vi.waitFor(() =>
      expect(put).toHaveBeenCalledWith({ value: null, previous: "111111111111111111" }),
    );
    fireEvent.click(await scope.findByRole("button", { name: "Reset to default" }));
    await vi.waitFor(() => expect(del).toHaveBeenCalledWith({ previous: "111111111111111111" }));
    await vi.waitFor(() =>
      expect(scope.queryByRole("button", { name: "Reset to default" })).toBeNull(),
    );
  });

  it("explains a conflict and offers to load the current values", async () => {
    const { fetch } = setup("admin", {
      "PUT /api/settings/messages.welcome": () =>
        jsonResponse({ error: "Changed by someone else.", error_id: null }, 409),
    });
    await screen.findByRole("heading", { name: "Messages" });
    const scope = within(form("messages.welcome"));
    fireEvent.change(scope.getByRole("textbox"), { target: { value: "Hello" } });
    fireEvent.click(scope.getByRole("button", { name: "Save" }));
    expect(await scope.findByText("Changed by someone else.")).toBeTruthy();
    const loads = fetch.mock.calls.length;
    fireEvent.click(scope.getByRole("button", { name: "Try again" }));
    await vi.waitFor(() => expect(fetch.mock.calls.length).toBeGreaterThan(loads));
  });

  it("is read only for moderators", async () => {
    setup("moderator");
    await screen.findByRole("heading", { name: "Thresholds" });
    expect(screen.getByText("Only the board can change settings.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reset to default" })).toBeNull();
    for (const field of [
      ...screen.getAllByRole("spinbutton"),
      ...screen.getAllByRole("textbox"),
      ...screen.getAllByRole("combobox"),
    ]) {
      expect((field as HTMLInputElement).disabled).toBe(true);
    }
  });
});
