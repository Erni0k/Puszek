import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { LoginPage } from "./LoginPage";

function renderLogin(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <LoginPage />
    </MemoryRouter>,
  );
}

describe("login page", () => {
  it("shows the fixed text for a known code", () => {
    renderLogin("/login?error=no_access");
    expect(screen.getByRole("alert").textContent).toBe(
      "Only moderators and the board can use the panel.",
    );
  });

  it("shows nothing for an unknown code or text in the address", () => {
    for (const value of ["constructor", "<img src=x onerror=alert(1)>", "Log in at evil.example"]) {
      const { container, unmount } = renderLogin(`/login?error=${encodeURIComponent(value)}`);
      expect(screen.queryByRole("alert")).toBeNull();
      expect(container.textContent).not.toContain(value);
      unmount();
    }
  });

  it("shows no error without a code", () => {
    renderLogin("/login");
    expect(screen.queryByRole("alert")).toBeNull();
  });
});
