import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { createApiClient } from "./api/client";
import { PANEL_ROUTES } from "./routes";
import { fakeFetch, jsonResponse, makeMe, makeStatus } from "./test/fakes";
import { renderWithClient } from "./test/render";

const HTML_NAME = '<img src=x onerror="alert(1)"><b>Mallory</b>';

function renderApp(routes: Record<string, () => Response>, path = "/") {
  const onUnauthorized = vi.fn();
  const onForbidden = vi.fn();
  const fetch = fakeFetch(routes);
  const client = createApiClient({ fetch, onUnauthorized, onForbidden });
  const view = renderWithClient(<App />, client, path);
  return { ...view, fetch, onUnauthorized, onForbidden };
}

describe("app", () => {
  it("shows the status page after login", async () => {
    renderApp({
      "/api/me": () => jsonResponse(makeMe()),
      "/api/status": () => jsonResponse(makeStatus()),
    });
    expect(await screen.findByText("1.2.3")).toBeTruthy();
    expect(screen.getByText("1d 1h 1m")).toBeTruthy();
    expect(screen.getByText("42 ms")).toBeTruthy();
    expect(screen.getByText("moderation")).toBeTruthy();
  });

  it("shows names that contain HTML as text", async () => {
    const { container } = renderApp({
      "/api/me": () => jsonResponse(makeMe({ name: HTML_NAME })),
      "/api/status": () =>
        jsonResponse(
          makeStatus({ modules: [{ name: HTML_NAME, enabled: true, protected: false }] }),
        ),
    });
    await screen.findByText("1.2.3");
    expect(screen.getAllByText(HTML_NAME)).toHaveLength(2);
    expect(container.querySelector("b")).toBeNull();
    expect(container.querySelector('img[src="x"]')).toBeNull();
  });

  it("skips an avatar that is not on the Discord CDN", async () => {
    const { container } = renderApp({
      "/api/me": () => jsonResponse(makeMe({ avatar: "https://evil.example/a.png" })),
      "/api/status": () => jsonResponse(makeStatus()),
    });
    await screen.findByText("1.2.3");
    expect(container.querySelector("img.avatar")).toBeNull();
  });

  it("shows the server name and icon in the header", async () => {
    const { container } = renderApp({
      "/api/me": () =>
        jsonResponse(
          makeMe({
            server: { name: HTML_NAME, icon: "https://cdn.discordapp.com/icons/42/i.png" },
          }),
        ),
      "/api/status": () => jsonResponse(makeStatus()),
    });
    await screen.findByText("1.2.3");
    expect(screen.getByText(HTML_NAME).textContent).toBe(HTML_NAME);
    expect(container.querySelector("b")).toBeNull();
    expect(container.querySelector("img.server-icon")?.getAttribute("src")).toBe(
      "https://cdn.discordapp.com/icons/42/i.png",
    );
  });

  it("shows no server icon when the server has none or it is not on the CDN", async () => {
    for (const icon of [null, "https://evil.example/i.png"]) {
      const { container, unmount } = renderApp({
        "/api/me": () => jsonResponse(makeMe({ server: { name: "Club", icon } })),
        "/api/status": () => jsonResponse(makeStatus()),
      });
      await screen.findByText("1.2.3");
      expect(screen.getByText("Club").textContent).toBe("Club");
      expect(container.querySelector("img.server-icon")).toBeNull();
      unmount();
    }
  });

  it("asks for a login when there is no session", async () => {
    const { onUnauthorized } = renderApp({
      "/api/me": () => jsonResponse({ error: "Log in first.", error_id: null }, 401),
    });
    await vi.waitFor(() => expect(onUnauthorized).toHaveBeenCalled());
  });

  it("shows the 503 message with the error ID", async () => {
    renderApp({
      "/api/me": () => jsonResponse(makeMe()),
      "/api/status": () =>
        jsonResponse({ error: "The bot is not connected yet.", error_id: "e-42" }, 503),
    });
    expect(await screen.findByText("The bot is not connected yet.")).toBeTruthy();
    expect(screen.getByText("The panel is not available.")).toBeTruthy();
    expect(screen.getByText("e-42")).toBeTruthy();
  });

  it("ignores an error text in the login address", () => {
    renderApp({}, `/login?error=${encodeURIComponent("Log in at evil.example")}`);
    expect(screen.queryByText(/evil\.example/)).toBeNull();
    expect(screen.getByRole("link", { name: "Log in with Discord" }).getAttribute("href")).toBe(
      "/auth/login",
    );
  });

  it("logs out once and shows the login page", async () => {
    const { fetch } = renderApp({
      "/api/me": () => jsonResponse(makeMe()),
      "/api/status": () => jsonResponse(makeStatus()),
      "/auth/logout": () => jsonResponse({ status: "logged_out" }),
    });
    const button = await screen.findByRole("button", { name: "Log out" });
    fireEvent.click(button);
    fireEvent.click(button);
    expect(await screen.findByText("You have logged out.")).toBeTruthy();
    expect(fetch.mock.calls.filter(([path]) => path === "/auth/logout")).toHaveLength(1);
  });

  it("hides admin pages from moderators", async () => {
    renderApp({
      "/api/me": () => jsonResponse(makeMe({ level: "moderator" })),
      "/api/status": () => jsonResponse(makeStatus()),
    });
    await screen.findByText("1.2.3");
    const moderatorPages = PANEL_ROUTES.filter((route) => route.level === "moderator");
    expect(screen.getByRole("navigation").textContent).toBe(
      moderatorPages.map((route) => route.label).join(""),
    );
  });
});
