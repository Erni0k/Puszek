import { useLocation } from "react-router";

export function LoginPage() {
  const location = useLocation();
  const loggedOut = (location.state as { loggedOut?: boolean } | null)?.loggedOut === true;

  return (
    <main className="card">
      <h1>Puszek panel</h1>
      {loggedOut && (
        <p className="notice" role="status">
          You have logged out.
        </p>
      )}
      <p>Log in with your Discord account. The panel is open to moderators and the board.</p>
      <a className="button button-primary" href="/auth/login">
        Log in with Discord
      </a>
    </main>
  );
}
