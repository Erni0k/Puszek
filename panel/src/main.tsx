import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";
import { App } from "./App";
import { createApiClient } from "./api/client";
import { ApiProvider } from "./api/context";
import "./styles.css";

const client = createApiClient({
  onUnauthorized: () => void router.navigate("/login", { replace: true }),
  onForbidden: () => void router.navigate("/no-access", { replace: true }),
});

const router = createBrowserRouter([
  {
    path: "*",
    element: (
      <ApiProvider client={client}>
        <App />
      </ApiProvider>
    ),
  },
]);

const root = document.getElementById("root");
if (root === null) throw new Error("index.html has no #root element");

createRoot(root).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);
