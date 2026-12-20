import { vi } from "vitest";
import { App } from "../App";
import { createApiClient, type Level } from "../api/client";
import { jsonResponse, makeMe } from "./fakes";
import { renderWithClient } from "./render";

type Routes = Record<string, (body: unknown) => Response>;

/** A fetch that answers "METHOD path" from a table and records the JSON bodies. */
export function methodFetch(routes: Routes) {
  return vi.fn<typeof fetch>(async (input, init) => {
    const method = init?.method ?? "GET";
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
    const answer = routes[`${method} ${String(input)}`];
    return answer ? answer(body) : jsonResponse({ error: "Not found.", error_id: null }, 404);
  });
}

export function renderPage(path: string, routes: Routes, level: Level = "moderator") {
  const fetch = methodFetch({ "GET /api/me": () => jsonResponse(makeMe({ level })), ...routes });
  const client = createApiClient({ fetch, onUnauthorized: vi.fn(), onForbidden: vi.fn() });
  return { ...renderWithClient(<App />, client, path), fetch };
}

export function sent(fetch: ReturnType<typeof methodFetch>, method: string, path: string) {
  return fetch.mock.calls
    .filter(([input, init]) => String(input) === path && init?.method === method)
    .map(([, init]) => JSON.parse(String(init?.body)));
}
