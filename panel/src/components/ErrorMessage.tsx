import type { ApiError } from "../api/client";

export function ErrorMessage({ error, onRetry }: { error: ApiError; onRetry?: () => void }) {
  return (
    <div className="notice notice-error" role="alert">
      {error.status === 503 && <p className="notice-title">The panel is not available.</p>}
      <p>{error.message}</p>
      {error.retryAfter !== null && <p>Try again in {error.retryAfter} s.</p>}
      {error.errorId !== null && (
        <p className="muted">
          Error ID: <code>{error.errorId}</code>
        </p>
      )}
      {onRetry && (
        <button type="button" className="button" onClick={onRetry}>
          Try again
        </button>
      )}
    </div>
  );
}
