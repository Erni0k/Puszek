import { describe, expect, it, vi } from "vitest";
import { fakeFetch, jsonResponse, makeMe } from "../test/fakes";
import { ApiError, createApiClient } from "./client";

function setup(routes: Record<string, () => Response>) {
  const fetch = fakeFetch(routes);
  const onUnauthorized = vi.fn();
  const onForbidden = vi.fn();
  const client = createApiClient({ fetch, onUnauthorized, onForbidden });
  return { client, fetch, onUnauthorized, onForbidden };
}

function headersOf(fetch: ReturnType<typeof fakeFetch>, call: number): Record<string, string> {
  return fetch.mock.calls[call]?.[1]?.headers as Record<string, string>;
}

describe("api client", () => {
  it("sends GET requests with same-origin credentials and no CSRF token", async () => {
    const { client, fetch } = setup({ "/api/me": () => jsonResponse(makeMe()) });
    await client.me();
    const init = fetch.mock.calls[0]?.[1];
    expect(init?.method).toBe("GET");
    expect(init?.credentials).toBe("same-origin");
    expect(init?.body).toBeUndefined();
    expect(headersOf(fetch, 0)["X-CSRF-Token"]).toBeUndefined();
  });

  it("sends the CSRF token from /api/me and a JSON body with changes", async () => {
    const { client, fetch } = setup({
      "/api/me": () => jsonResponse(makeMe({ csrf_token: "token-1" })),
      "/auth/logout": () => jsonResponse({ status: "logged_out" }),
    });
    await client.me();
    await client.logout();
    const init = fetch.mock.calls[1]?.[1];
    expect(init?.method).toBe("POST");
    expect(init?.credentials).toBe("same-origin");
    expect(init?.body).toBe("{}");
    expect(headersOf(fetch, 1)).toMatchObject({
      "X-CSRF-Token": "token-1",
      "Content-Type": "application/json",
    });
  });

  it("forgets the CSRF token after logout", async () => {
    const { client, fetch } = setup({
      "/api/me": () => jsonResponse(makeMe()),
      "/auth/logout": () => jsonResponse({ status: "logged_out" }),
    });
    await client.me();
    await client.logout();
    await client.post("/auth/logout");
    expect(headersOf(fetch, 2)["X-CSRF-Token"]).toBeUndefined();
  });

  it("calls onUnauthorized on 401", async () => {
    const { client, onUnauthorized, onForbidden } = setup({
      "/api/me": () => jsonResponse({ error: "Log in first.", error_id: null }, 401),
    });
    await expect(client.me()).rejects.toMatchObject({ status: 401, message: "Log in first." });
    expect(onUnauthorized).toHaveBeenCalledOnce();
    expect(onForbidden).not.toHaveBeenCalled();
  });

  it("calls onForbidden when /api/me answers 403", async () => {
    const { client, onUnauthorized, onForbidden } = setup({
      "/api/me": () => jsonResponse({ error: "No access.", error_id: null }, 403),
    });
    await expect(client.me()).rejects.toBeInstanceOf(ApiError);
    expect(onForbidden).toHaveBeenCalledOnce();
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  it("checks /api/me after a 403 elsewhere and leaves the error to the page", async () => {
    const { client, fetch, onForbidden } = setup({
      "/api/me": () => jsonResponse(makeMe({ csrf_token: "fresh" })),
      "/api/settings": () => jsonResponse({ error: "Needs admin.", error_id: null }, 403),
      "/auth/logout": () => jsonResponse({ status: "logged_out" }),
    });
    await expect(client.post("/api/settings")).rejects.toMatchObject({
      status: 403,
      message: "Needs admin.",
    });
    expect(fetch.mock.calls[1]?.[0]).toBe("/api/me");
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(onForbidden).not.toHaveBeenCalled();
    await client.post("/auth/logout");
    expect(headersOf(fetch, 2)["X-CSRF-Token"]).toBe("fresh");
  });

  it("calls onForbidden when the check after a 403 fails too", async () => {
    const { client, onForbidden } = setup({
      "/api/me": () => jsonResponse({ error: "No access.", error_id: null }, 403),
      "/api/status": () => jsonResponse({ error: "No access.", error_id: null }, 403),
    });
    await expect(client.status()).rejects.toBeInstanceOf(ApiError);
    await vi.waitFor(() => expect(onForbidden).toHaveBeenCalledOnce());
  });

  it("returns the 503 message and the error ID without redirecting", async () => {
    const { client, onUnauthorized, onForbidden } = setup({
      "/api/status": () =>
        jsonResponse({ error: "The panel module is disabled.", error_id: "abc123" }, 503),
    });
    const error = await client.status().catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({
      status: 503,
      message: "The panel module is disabled.",
      errorId: "abc123",
    });
    expect(onUnauthorized).not.toHaveBeenCalled();
    expect(onForbidden).not.toHaveBeenCalled();
  });

  it("reads Retry-After on 429", async () => {
    const { client } = setup({
      "/api/status": () =>
        jsonResponse({ error: "Too many requests.", error_id: null }, 429, { "Retry-After": "30" }),
    });
    await expect(client.status()).rejects.toMatchObject({ status: 429, retryAfter: 30 });
  });

  it("falls back to a generic message for a body that is not JSON", async () => {
    const { client } = setup({ "/api/status": () => new Response("Bad gateway", { status: 502 }) });
    await expect(client.status()).rejects.toMatchObject({
      status: 502,
      message: "The request failed (HTTP 502).",
      errorId: null,
    });
  });

  it("reports a body that is not JSON on success as an ApiError", async () => {
    const { client } = setup({ "/api/status": () => new Response("<html>", { status: 200 }) });
    await expect(client.status()).rejects.toMatchObject({ status: 200, errorId: null });
  });

  it("treats logout of an ended session as logged out and forgets the token", async () => {
    let calls = 0;
    const { client, fetch, onUnauthorized } = setup({
      "/api/me": () => jsonResponse(makeMe()),
      "/auth/logout": () =>
        calls++ === 0
          ? jsonResponse({ error: "Log in first.", error_id: null }, 401)
          : jsonResponse({ status: "logged_out" }),
    });
    await client.me();
    await expect(client.logout()).resolves.toBeUndefined();
    expect(onUnauthorized).toHaveBeenCalledOnce();
    await client.post("/auth/logout");
    expect(headersOf(fetch, 2)["X-CSRF-Token"]).toBeUndefined();
  });

  it("reports a network failure as status 0", async () => {
    const client = createApiClient({
      fetch: () => Promise.reject(new TypeError("Failed to fetch")),
      onUnauthorized: vi.fn(),
      onForbidden: vi.fn(),
    });
    await expect(client.status()).rejects.toMatchObject({ status: 0 });
  });
});
