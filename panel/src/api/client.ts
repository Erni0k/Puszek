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

const ME_PATH = "/api/me";
const NETWORK_ERROR = "Cannot reach the bot.";
const INVALID_RESPONSE = "The bot sent an answer the panel cannot read.";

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
      if (error.status === 403) {
        // A 403 from /api/me means the panel access is gone. Elsewhere it may only be a
        // missing level or a stale CSRF token, so ask /api/me: it ends up on the right page
        // and loads a fresh token, and this request's error stays on the page that made it.
        if (path === ME_PATH) onForbidden();
        else void me().catch(() => undefined);
      }
      throw error;
    }
    try {
      return (await response.json()) as T;
    } catch {
      throw new ApiError(response.status, INVALID_RESPONSE);
    }
  }

  async function me(): Promise<Me> {
    const answer = await get<Me>(ME_PATH);
    csrfToken = answer.csrf_token;
    return answer;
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
    me,
    status: () => get<Status>("/api/status"),
    /** Ends the session. A session that has already ended (401) counts as logged out. */
    async logout(): Promise<void> {
      try {
        await post("/auth/logout");
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 401)) throw error;
      } finally {
        csrfToken = null;
      }
    },

    // Settings and modules (bot/cogs/panel/routes_settings.py)
    settings: () => get<SettingsList>("/api/settings"),
    /** `previous` is the value the change is based on; the bot answers 409 if it changed. */
    updateSetting: (key: string, value: SettingValue, previous: SettingValue) =>
      put<Setting>(`/api/settings/${encodeURIComponent(key)}`, { value, previous }),
    resetSetting: (key: string, previous: SettingValue) =>
      del<Setting>(`/api/settings/${encodeURIComponent(key)}`, { previous }),
    guildChannels: () => get<GuildChannels>("/api/guild/channels"),
    guildRoles: () => get<GuildRoles>("/api/guild/roles"),
    modules: () => get<ModuleList>("/api/modules"),
    updateModule: (name: string, enabled: boolean) =>
      put<ModuleUpdate>(`/api/modules/${encodeURIComponent(name)}`, { enabled }),
  };
}

// Settings and modules (bot/cogs/panel/routes_settings.py)

/** Channel and role IDs are strings, numbers are numbers, text is text. */
export type SettingValue = string | number | null;

export type SettingType = "channel" | "role" | "int" | "text";

export interface Setting {
  key: string;
  section: string;
  type: SettingType;
  description: string;
  value: SettingValue;
  default: SettingValue;
  changed: boolean;
  nullable: boolean;
  minimum: number;
  maximum: number;
  max_length: number;
}

export interface SettingsList {
  settings: Setting[];
}

export interface GuildChannel {
  id: string;
  name: string;
  category: string | null;
  bot_can_post: boolean;
}

export interface GuildChannels {
  channels: GuildChannel[];
}

export interface GuildRole {
  id: string;
  name: string;
  color: string | null;
  problem: string | null;
}

export interface GuildRoles {
  roles: GuildRole[];
}

export interface ModuleList {
  modules: ModuleStatus[];
}

export interface ModuleUpdate {
  module: ModuleStatus;
  synced: boolean;
  message: string;
}
