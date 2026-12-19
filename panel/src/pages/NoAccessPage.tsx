export function NoAccessMessage() {
  return (
    <div className="notice notice-error" role="alert">
      <p>You do not have access to this page.</p>
    </div>
  );
}

export function NoAccessPage() {
  return (
    <main className="card">
      <h1>No access</h1>
      <p>
        The panel is open to moderators and the board only. If you lost a staff role, your panel
        session has ended.
      </p>
      <a className="button" href="/auth/login">
        Log in with a different account
      </a>
    </main>
  );
}
