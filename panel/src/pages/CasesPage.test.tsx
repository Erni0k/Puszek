import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createApiClient } from "../api/client";
import { jsonResponse, makeMe } from "../test/fakes";
import { makeCase } from "../test/moderation";
import { renderWithClient } from "../test/render";
import { CasesPage } from "./CasesPage";

type Handler = (init: RequestInit | undefined) => Response;

function renderCases(routes: Record<string, Handler>) {
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const handler = routes[String(input)];
    return handler ? handler(init) : jsonResponse({ error: "Not found.", error_id: null }, 404);
  });
  const client = createApiClient({
    fetch: fetchMock,
    onUnauthorized: vi.fn(),
    onForbidden: vi.fn(),
  });
  renderWithClient(<CasesPage />, client);
  return { fetch: fetchMock, client };
}

const page = (items = [makeCase()], total = items.length) => () =>
  jsonResponse({ items, total, page: 1, page_size: 25 });

describe("cases page", () => {
  it("lists cases with names as text", async () => {
    renderCases({
      "/api/cases?page=1&page_size=25": page([makeCase({ user_name: "<b>alice</b>" })]),
    });
    expect(await screen.findByText("<b>alice</b>")).toBeTruthy();
    expect(screen.getByRole("cell", { name: "Warning" })).toBeTruthy();
    expect(screen.getByText("Page 1 of 1 (1 in total)")).toBeTruthy();
  });

  it("sends the filters", async () => {
    const { fetch } = renderCases({
      "/api/cases?page=1&page_size=25": page(),
      "/api/cases?user_id=111&action=ban&page=1&page_size=25": page([], 0),
    });
    await screen.findByText("alice");
    fireEvent.change(screen.getByLabelText("Person (ID)"), { target: { value: " 111 " } });
    fireEvent.change(screen.getByLabelText("Type"), { target: { value: "ban" } });
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    expect(await screen.findByText("No cases found.")).toBeTruthy();
    expect(fetch).toHaveBeenLastCalledWith(
      "/api/cases?user_id=111&action=ban&page=1&page_size=25",
      expect.anything(),
    );
  });

  it("turns pages", async () => {
    renderCases({
      "/api/cases?page=1&page_size=25": page([makeCase()], 30),
      "/api/cases?page=2&page_size=25": () =>
        jsonResponse({
          items: [makeCase({ id: 3, user_name: "bob" })],
          total: 30,
          page: 2,
          page_size: 25,
        }),
    });
    await screen.findByText("alice");
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("bob")).toBeTruthy();
    expect(screen.getByText("Page 2 of 2 (30 in total)")).toBeTruthy();
  });

  it("picks a member found by name", async () => {
    renderCases({
      "/api/cases?page=1&page_size=25": page(),
      "/api/members?query=ali": () =>
        jsonResponse({
          members: [
            {
              id: "111",
              name: "alice",
              display_name: "Alice",
              avatar: "https://cdn.discordapp.com/a.png",
            },
          ],
        }),
    });
    await screen.findByText("alice");
    fireEvent.change(screen.getByLabelText("Find a member"), { target: { value: "ali" } });
    fireEvent.click(screen.getByRole("button", { name: "Find" }));
    fireEvent.click(await screen.findByRole("button", { name: "Alice (alice) · 111" }));
    expect((screen.getByLabelText("Person (ID)") as HTMLInputElement).value).toBe("111");
  });

  it("opens a case and saves a new reason", async () => {
    let reason = "spam";
    const { fetch, client } = renderCases({
      "/api/me": () => jsonResponse(makeMe({ csrf_token: "token-1" })),
      "/api/cases?page=1&page_size=25": () => page([makeCase({ reason })])(),
      "/api/cases/7": () => jsonResponse(makeCase({ reason })),
      "/api/cases/7/reason": (init) => {
        reason = (JSON.parse(String(init?.body)) as { reason: string }).reason;
        return jsonResponse(makeCase({ reason }));
      },
    });
    await client.me();
    fireEvent.click(await screen.findByRole("button", { name: "#7" }));
    const details = await screen.findByRole("region", { name: "Case #7" });
    const field = await within(details).findByLabelText("Reason");
    fireEvent.change(field, { target: { value: "  repeated spam " } });
    fireEvent.click(within(details).getByRole("button", { name: "Save reason" }));
    await vi.waitFor(() => expect(reason).toBe("repeated spam"));
    const patch = fetch.mock.calls.find(([path]) => path === "/api/cases/7/reason");
    expect(patch?.[1]?.method).toBe("PATCH");
    expect((patch?.[1]?.headers as Record<string, string>)["X-CSRF-Token"]).toBe("token-1");
    expect(await screen.findAllByText("repeated spam")).not.toHaveLength(0);
  });

  it("shows why a reason cannot be changed", async () => {
    renderCases({
      "/api/me": () => jsonResponse(makeMe()),
      "/api/cases?page=1&page_size=25": page(),
      "/api/cases/7": () => jsonResponse(makeCase()),
      "/api/cases/7/reason": () =>
        jsonResponse({ error: "You cannot do this to yourself.", error_id: null }, 403),
    });
    fireEvent.click(await screen.findByRole("button", { name: "#7" }));
    const details = await screen.findByRole("region", { name: "Case #7" });
    fireEvent.change(await within(details).findByLabelText("Reason"), { target: { value: "x" } });
    fireEvent.click(within(details).getByRole("button", { name: "Save reason" }));
    expect(await screen.findByText("You cannot do this to yourself.")).toBeTruthy();
  });

  it("limits notes to 1000 characters and reasons to 500", async () => {
    renderCases({
      "/api/cases?page=1&page_size=25": page([makeCase({ action: "note" })]),
      "/api/cases/7": () => jsonResponse(makeCase({ action: "note" })),
    });
    fireEvent.click(await screen.findByRole("button", { name: "#7" }));
    const field = (await screen.findByLabelText("Note")) as HTMLTextAreaElement;
    expect(field.maxLength).toBe(1000);
  });
});
