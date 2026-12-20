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
    ...eventEndpoints(get, post, del),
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
  };
}

// --- Events and announcements (bot/cogs/panel/routes_events.py) ---------------------------
// Times come as ISO UTC and as text in the bot's zone (`timezone`), e.g. "2026-12-10 18:00".

export interface ChannelOption {
  id: string;
  name: string;
}

export interface EventItem {
  id: number;
  title: string;
  description: string;
  location: string | null;
  voice_channel_id: string | null;
  channel_id: string;
  start_at: string;
  end_at: string;
  start_local: string;
  end_local: string;
  weekly: boolean;
  status: string;
  signups: number;
  message_url: string | null;
}

export interface EventList {
  timezone: string;
  events: EventItem[];
  channels: ChannelOption[];
  voice_channels: ChannelOption[];
}

export interface EventCreate {
  title: string;
  description: string;
  /** In the bot's zone, e.g. "2026-12-10T18:00". */
  start: string;
  /** A full date and time, or only "HH:MM" on the start day. */
  end: string;
  location?: string | null;
  voice_channel_id?: string | null;
  /** Leave out for channels.events. */
  channel_id?: string | null;
  weekly?: boolean;
}

export interface EventCancelled {
  event: EventItem;
  notified: number;
}

/** One row of the attendance export; the keys are the CSV columns. */
export interface AttendanceEntry {
  user_id: string;
  name: string;
  signed_up: boolean;
  checked_in: boolean;
  checked_in_at: string | null;
}

export interface Attendance {
  timezone: string;
  event: EventItem;
  rows: AttendanceEntry[];
}

export interface AnnouncementCreate {
  channel_id: string;
  role_id?: string | null;
  title?: string | null;
  content: string;
  /** In the bot's zone; leave out to post now. */
  send_at?: string | null;
  dry_run?: boolean;
}

export interface Mentions {
  everyone: boolean;
  users: boolean;
  roles: string[];
}

export interface AnnouncementPreview {
  channel_id: string;
  channel_name: string;
  role_id: string | null;
  role_name: string | null;
  content: string | null;
  embed_title: string | null;
  embed_description: string | null;
  allowed_mentions: Mentions;
  warning: string | null;
  send_at: string | null;
  send_at_local: string | null;
}

export interface ScheduledItem {
  id: number;
  channel_id: string;
  role_id: string | null;
  title: string | null;
  content: string;
  send_at: string;
  send_at_local: string;
  created_by: string;
}

export interface AnnouncementList {
  timezone: string;
  scheduled: ScheduledItem[];
  channels: ChannelOption[];
  roles: ChannelOption[];
}

export interface AnnouncementResult {
  status: "preview" | "posted" | "scheduled";
  preview: AnnouncementPreview;
  message_url: string | null;
  scheduled: ScheduledItem | null;
}

const eventPath = (id: number) => `/api/events/${encodeURIComponent(id)}`;

/** The attendance CSV. A plain link: the session cookie goes with it. */
export const attendanceCsvUrl = (id: number) => `${eventPath(id)}/attendance?format=csv`;

function eventEndpoints(
  get: <T>(path: string) => Promise<T>,
  post: <T>(path: string, body: unknown) => Promise<T>,
  del: <T>(path: string) => Promise<T>,
) {
  return {
    events: () => get<EventList>("/api/events"),
    createEvent: (body: EventCreate) => post<EventItem>("/api/events", body),
    cancelEvent: (id: number) => del<EventCancelled>(eventPath(id)),
    attendance: (id: number) => get<Attendance>(`${eventPath(id)}/attendance`),
    announcements: () => get<AnnouncementList>("/api/announcements"),
    createAnnouncement: (body: AnnouncementCreate) =>
      post<AnnouncementResult>("/api/announcements", body),
    cancelAnnouncement: (id: number) =>
      del<ScheduledItem>(`/api/announcements/${encodeURIComponent(id)}`),
  };
}
