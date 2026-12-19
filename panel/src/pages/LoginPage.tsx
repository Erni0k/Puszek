import { useLocation, useSearchParams } from "react-router";

const MAX_ERROR_LENGTH = 200;

export function LoginPage() {
  const [params] = useSearchParams();
  const location = useLocation();
  const error = params.get("error")?.slice(0, MAX_ERROR_LENGTH);
  const loggedOut = (location.state as { loggedOut?: boolean } | null)?.loggedOut === true;

  return (
    <main className="card">
      <h1>Puszek panel</h1>
      {loggedOut && <p className="notice">You have logged out.</p>}
      {error && (
        <p className="notice notice-error" role="alert">
          The login failed: {error}
        </p>
      )}
      <p>Log in with your Discord account. The panel is open to moderators and the board.</p>
      <a className="button button-primary" href="/auth/login">
        Log in with Discord
      </a>
    </main>
  );
}
