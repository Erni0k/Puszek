import { useState } from "react";
import { Outlet, useNavigate } from "react-router";
import { ApiError, type ApiClient } from "../api/client";
import { SessionProvider, useApi } from "../api/context";
import { useApiData } from "../api/useApiData";
import { PANEL_ROUTES } from "../routes";
import { Avatar } from "./Avatar";
import { ErrorMessage } from "./ErrorMessage";
import { Navigation } from "./Navigation";

const loadMe = (client: ApiClient) => client.me();

export function Layout() {
  const { result, reload } = useApiData(loadMe);
  if (result.state === "loading") {
    return (
      <p className="page-message" role="status">
        Loading…
      </p>
    );
  }
  if (result.state === "error") {
    return (
      <main className="page-message">
        <ErrorMessage error={result.error} onRetry={reload} />
      </main>
    );
  }
  const me = result.data;
  return (
    <SessionProvider me={me}>
      <div className="app">
        <header className="header">
          <span className="brand">
            <Avatar url={me.server.icon} className="server-icon" />
            <span className="server-name">{me.server.name}</span>
            <span className="brand-sub">Puszek panel</span>
          </span>
          <Navigation routes={PANEL_ROUTES} level={me.level} />
          <div className="user">
            <Avatar url={me.avatar} />
            <span className="user-name">{me.name}</span>
            <span className="badge">{me.level}</span>
            <LogoutButton />
          </div>
        </header>
        <main className="content">
          <Outlet />
        </main>
      </div>
    </SessionProvider>
  );
}

function LogoutButton() {
  const client = useApi();
  const navigate = useNavigate();
  const [error, setError] = useState<ApiError | null>(null);
  const [pending, setPending] = useState(false);

  async function logout() {
    setPending(true);
    setError(null);
    try {
      await client.logout();
    } catch (caught) {
      setPending(false);
      if (caught instanceof ApiError) {
        setError(caught);
        return;
      }
      throw caught;
    }
    await navigate("/login", { replace: true, state: { loggedOut: true } });
  }

  return (
    <>
      <button type="button" className="button" disabled={pending} onClick={() => void logout()}>
        {pending ? "Logging out…" : "Log out"}
      </button>
      {error && <ErrorMessage error={error} />}
    </>
  );
}
