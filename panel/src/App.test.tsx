import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { createApiClient } from "./api/client";
import { fakeFetch, jsonResponse, makeMe, makeStatus } from "./test/fakes";
import { renderWithClient } from "./test/render";

const HTML_NAME = '<img src=x onerror="alert(1)"><b>Mallory</b>';

function renderApp(routes: Record<string, () => Response>, path = "/") {
  const onUnauthorized = vi.fn();
  const onForbidden = vi.fn();
  const client = createApiClient({ fetch: fakeFetch(routes), onUnauthorized, onForbidden });
  const view = renderWithClient(<App />, client, path);
  return { ...view, onUnauthorized, onForbidden };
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
        jsonResponse(makeStatus({ modules: [{ name: HTML_NAME, enabled: true, protected: false }] })),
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
    expect(container.querySelector("img")).toBeNull();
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

  it("shows the login error from the address as text", () => {
    renderApp({}, `/login?error=${encodeURIComponent("<b>denied</b>")}`);
    expect(screen.getByText("The login failed: <b>denied</b>")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Log in with Discord" }).getAttribute("href")).toBe(
      "/auth/login",
    );
  });

  it("hides admin pages from moderators", async () => {
    renderApp({
      "/api/me": () => jsonResponse(makeMe({ level: "moderator" })),
      "/api/status": () => jsonResponse(makeStatus()),
    });
    await screen.findByText("1.2.3");
    expect(screen.getByRole("navigation").textContent).toBe("Status");
  });
});
