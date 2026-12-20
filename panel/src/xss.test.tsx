import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { jsonResponse, makeMe } from "./test/fakes";
import { renderPage } from "./test/pages";

// The payload from the pentest checklist in docs/SECURITY-REVIEW.md.
const PAYLOAD = "<img src=x onerror=alert(1)>";

describe("names from Discord", () => {
  it("shows a nickname, a channel and a role named like HTML as text", async () => {
    const { container } = renderPage(
      "/settings",
      {
        "GET /api/me": () => jsonResponse(makeMe({ name: PAYLOAD, level: "admin" })),
        "GET /api/settings": () =>
          jsonResponse({
            settings: [
              {
                key: "channels.mod_log",
                section: "channels",
                type: "channel",
                description: "Moderation log",
                value: "111",
                default: null,
                changed: true,
                nullable: true,
                minimum: 0,
                maximum: 0,
                max_length: 0,
              },
              {
                key: "roles.member",
                section: "roles",
                type: "role",
                description: "Member role",
                value: "222",
                default: null,
                changed: true,
                nullable: true,
                minimum: 0,
                maximum: 0,
                max_length: 0,
              },
            ],
          }),
        "GET /api/guild/channels": () =>
          jsonResponse({
            channels: [{ id: "111", name: PAYLOAD, category: PAYLOAD, bot_can_post: true }],
          }),
        "GET /api/guild/roles": () =>
          jsonResponse({ roles: [{ id: "222", name: PAYLOAD, color: null, problem: null }] }),
      },
      "admin",
    );
    await screen.findByRole("heading", { name: "Roles" });
    expect(screen.getByText(PAYLOAD, { selector: ".user-name" })).toBeTruthy();
    const channel = screen.getByRole("form", { name: "channels.mod_log" });
    expect(within(channel).getByRole("option", { name: `${PAYLOAD} / #${PAYLOAD}` })).toBeTruthy();
    const role = screen.getByRole("form", { name: "roles.member" });
    expect(within(role).getByRole("option", { name: `@${PAYLOAD}` })).toBeTruthy();
    expect(container.querySelector('img[src="x"]')).toBeNull();
    expect(container.querySelector("[onerror]")).toBeNull();
  });
});
