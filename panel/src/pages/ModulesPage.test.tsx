import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { createApiClient, type ModuleStatus } from "../api/client";
import { SessionProvider } from "../api/context";
import { jsonResponse, makeMe } from "../test/fakes";
import { renderWithClient } from "../test/render";
import { ModulesPage } from "./ModulesPage";

const MODULES: ModuleStatus[] = [
  { name: "admin", enabled: true, protected: true },
  { name: "feeds", enabled: true, protected: false },
  { name: "moderation", enabled: false, protected: false },
];

function setup(level: "moderator" | "admin", update?: (body: unknown) => Response) {
  const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
    const key = `${init?.method ?? "GET"} ${String(input)}`;
    if (key === "GET /api/modules") return jsonResponse({ modules: MODULES });
    if (key.startsWith("PUT /api/modules/") && update && typeof init?.body === "string") {
      return update(JSON.parse(init.body));
    }
    return jsonResponse({ error: "Not found.", error_id: null }, 404);
  });
  const client = createApiClient({
    fetch: fetchMock,
    onUnauthorized: vi.fn(),
    onForbidden: vi.fn(),
  });
  renderWithClient(
    <SessionProvider me={makeMe({ level })}>
      <ModulesPage />
    </SessionProvider>,
    client,
  );
  return { fetch: fetchMock };
}

const toggle = (name: string) =>
  screen.findByRole("switch", { name: `Module ${name}` }) as Promise<HTMLButtonElement>;

describe("modules page", () => {
  it("asks before turning a module off", async () => {
    const update = vi.fn(() =>
      jsonResponse({
        module: { name: "feeds", enabled: false, protected: false },
        synced: true,
        message: "Module feeds disabled.",
      }),
    );
    const { fetch } = setup("admin", update);
    fireEvent.click(await toggle("feeds"));
    expect(screen.getByText(/Turn off feeds\?/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(fetch).toHaveBeenCalledTimes(1);

    fireEvent.click(await toggle("feeds"));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect(await screen.findByText("Module feeds disabled.")).toBeTruthy();
    expect(update).toHaveBeenCalledWith({ enabled: false });
    expect(fetch.mock.calls[1]?.[0]).toBe("/api/modules/feeds");
    expect((await toggle("feeds")).getAttribute("aria-checked")).toBe("false");
  });

  it("warns when Discord kept the old command list and retries with the same state", async () => {
    const answers = [false, true];
    const update = vi.fn(() => {
      const synced = answers.shift() ?? true;
      return jsonResponse({
        module: { name: "moderation", enabled: true, protected: false },
        synced,
        message: synced
          ? "Module moderation enabled."
          : "The change is saved, but Discord did not update the command list.",
      });
    });
    setup("admin", update);
    fireEvent.click(await toggle("moderation"));
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    expect((await screen.findByRole("alert")).textContent).toContain("is saved, but Discord");

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("Module moderation enabled.")).toBeTruthy();
    expect(update).toHaveBeenNthCalledWith(2, { enabled: true });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("does not offer to turn off protected modules", async () => {
    setup("admin");
    expect((await toggle("admin")).disabled).toBe(true);
    expect((await toggle("feeds")).disabled).toBe(false);
  });

  it("is read only for moderators", async () => {
    setup("moderator");
    expect(await screen.findByText("Only the board can turn modules on and off.")).toBeTruthy();
    for (const button of screen.getAllByRole("switch")) {
      expect((button as HTMLButtonElement).disabled).toBe(true);
    }
  });
});
