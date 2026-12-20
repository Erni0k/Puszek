import { useLocation, useSearchParams } from "react-router";

/** Codes the bot sends with a failed login (LoginFailure in bot/cogs/panel/oauth.py).
 * Only these fixed texts are shown; any other value in the address is ignored. */
const LOGIN_FAILURES = new Map<string, string>([
  ["expired", "The login link has expired or was already used. Log in again."],
  ["browser", "The login was started in another browser or tab. Log in again."],
  ["cancelled", "The login was cancelled."],
  ["discord", "Discord did not confirm the login. Try again."],
  ["no_access", "Only moderators and the board can use the panel."],
  ["rate_limited", "Too many login attempts. Wait a minute and try again."],
  ["unavailable", "The panel is not available right now. Try again later."],
  ["failed", "The login failed. Try again."],
]);

export function LoginPage() {
  const location = useLocation();
  const [params] = useSearchParams();
  const loggedOut = (location.state as { loggedOut?: boolean } | null)?.loggedOut === true;
  const failure = LOGIN_FAILURES.get(params.get("error") ?? "");

  return (
    <main className="card">
      <h1>Puszek panel</h1>
      {loggedOut && (
        <p className="notice" role="status">
          You have logged out.
        </p>
      )}
      {failure && (
        <p className="notice notice-error" role="alert">
          {failure}
        </p>
      )}
      <p>Log in with your Discord account. The panel is open to moderators and the board.</p>
      <a className="button button-primary" href="/auth/login">
        Log in with Discord
      </a>
    </main>
  );
}
