// The only module that talks to the bot. Response types mirror bot/cogs/panel/schemas.py.

export type Level = "moderator" | "admin";

export interface Me {
  id: string;
  name: string;
  avatar: string;
  level: Level;
  csrf_token: string;
}

export interface ModuleStatus {
  name: string;
  enabled: boolean;
  protected: boolean;
}

export interface Status {
  version: string;
  started_at: string;
  uptime_seconds: number;
  latency_ms: number | null;
  member_count: number | null;
  modules: ModuleStatus[];
}

interface ErrorBody {
  error?: unknown;
  error_id?: unknown;
}

export class ApiError extends Error {
  readonly status: number;
  readonly errorId: string | null;
  readonly retryAfter: number | null;

  constructor(
    status: number,
    message: string,
    errorId: string | null = null,
    retryAfter: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.errorId = errorId;
    this.retryAfter = retryAfter;
  }
}

const NETWORK_ERROR = "Cannot reach the bot.";

const FALLBACK_MESSAGES: Record<number, string> = {
  401: "Your session has ended. Log in again.",
  403: "You do not have access to this.",
  429: "Too many requests.",
  503: "The panel is not available right now.",
};

async function toApiError(response: Response): Promise<ApiError> {
  let body: ErrorBody = {};
  try {
    body = (await response.json()) as ErrorBody;
  } catch {
    // Not JSON, e.g. a proxy error page: fall back to the generic message.
  }
  const message =
    typeof body.error === "string"
      ? body.error
      : (FALLBACK_MESSAGES[response.status] ?? `The request failed (HTTP ${response.status}).`);
  const errorId = typeof body.error_id === "string" ? body.error_id : null;
  const retryAfter = Number.parseInt(response.headers.get("Retry-After") ?? "", 10);
  return new ApiError(
    response.status,
    message,
    errorId,
    Number.isFinite(retryAfter) ? retryAfter : null,
  );
}

type Method = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export interface ApiClientOptions {
  onUnauthorized: () => void;
  onForbidden: () => void;
  fetch?: typeof fetch;
}

export type ApiClient = ReturnType<typeof createApiClient>;

export function createApiClient({
  onUnauthorized,
  onForbidden,
  fetch: fetchImpl = (...args) => fetch(...args),
}: ApiClientOptions) {
  let csrfToken: string | null = null;

  async function request<T>(method: Method, path: string, body?: unknown): Promise<T> {
    const headers: Record<string, string> = { Accept: "application/json" };
    const init: RequestInit = { method, headers, credentials: "same-origin" };
    if (method !== "GET") {
      // The bot refuses changes without the token, a JSON body and a same-origin Origin.
      if (csrfToken !== null) headers["X-CSRF-Token"] = csrfToken;
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body ?? {});
    }
    let response: Response;
    try {
      response = await fetchImpl(path, init);
    } catch {
      throw new ApiError(0, NETWORK_ERROR);
    }
    if (!response.ok) {
      const error = await toApiError(response);
      if (error.status === 401) onUnauthorized();
      if (error.status === 403) onForbidden();
      throw error;
    }
    return (await response.json()) as T;
  }

  const get = <T>(path: string) => request<T>("GET", path);
  const post = <T>(path: string, body: unknown = {}) => request<T>("POST", path, body);
  const put = <T>(path: string, body: unknown) => request<T>("PUT", path, body);
  const patch = <T>(path: string, body: unknown) => request<T>("PATCH", path, body);
  const del = <T>(path: string, body: unknown = {}) => request<T>("DELETE", path, body);

  return {
    get,
    post,
    put,
    patch,
    delete: del,
    async me(): Promise<Me> {
      const me = await get<Me>("/api/me");
      csrfToken = me.csrf_token;
      return me;
    },
    status: () => get<Status>("/api/status"),
    async logout(): Promise<void> {
      await post("/auth/logout");
      csrfToken = null;
    },
  };
}
