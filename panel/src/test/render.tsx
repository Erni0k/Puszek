import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter } from "react-router";
import type { ApiClient } from "../api/client";
import { ApiProvider } from "../api/context";

export function renderWithClient(ui: ReactElement, client: ApiClient, path = "/") {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <ApiProvider client={client}>{ui}</ApiProvider>
    </MemoryRouter>,
  );
}
