import { vi } from "vitest";
import type { Me, Status } from "../api/client";

export function jsonResponse(body: unknown, status = 200, headers: Record<string, string> = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export function makeMe(overrides: Partial<Me> = {}): Me {
  return {
    id: "123456789012345678",
    name: "Mod",
    avatar: "https://cdn.discordapp.com/avatars/1/a.png",
    level: "moderator",
    csrf_token: "csrf-token",
    server: { name: "Koło Cyber", icon: "https://cdn.discordapp.com/icons/42/i.png" },
    ...overrides,
  };
}

export function makeStatus(overrides: Partial<Status> = {}): Status {
  return {
    version: "1.2.3",
    started_at: "2026-12-01T10:00:00Z",
    uptime_seconds: 90061,
    latency_ms: 42,
    member_count: 250,
    modules: [
      { name: "moderation", enabled: true, protected: false },
      { name: "panel", enabled: true, protected: true },
    ],
    ...overrides,
  };
}

/** A fetch that answers each path from a table of responses. */
export function fakeFetch(routes: Record<string, () => Response>) {
  return vi.fn<typeof fetch>(async (input) => {
    const answer = routes[String(input)];
    return answer ? answer() : jsonResponse({ error: "Not found.", error_id: null }, 404);
  });
}
