// The only module that talks to the bot. Response types mirror bot/cogs/panel/schemas.py.

export type Level = "moderator" | "admin";

export interface ServerInfo {
  name: string;
  /** Discord CDN address of the server icon, or null when it has none. */
  icon: string | null;
}

export interface Me {
  id: string;
  name: string;
  avatar: string;
  level: Level;
  csrf_token: string;
  server: ServerInfo;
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

// --- Cases, logs, members and stats. Types mirror bot/cogs/panel/schemas_moderation.py. ---

export type CaseAction =
  | "warn"
  | "timeout"
  | "untimeout"
  | "kick"
  | "ban"
  | "unban"
  | "softban"
  | "note";

export interface ModCase {
  id: number;
  action: CaseAction;
  user_id: string;
  user_name: string;
  moderator_id: string;
  moderator_name: string | null;
  reason: string;
  duration_seconds: number | null;
  dm_sent: boolean | null;
  automatic: boolean;
  created_at: string;
  edited_by: string | null;
  edited_at: string | null;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export type LogChannelName = "message_log" | "member_log" | "server_log" | "mod_log";

export interface LogEvent {
  id: number;
  kind: string;
  log_channel: LogChannelName;
  channel_id: string | null;
  subject_id: string | null;
  actor_id: string | null;
  content: string;
  created_at: string;
}

export interface LogPage extends Page<LogEvent> {
  /** The log channels the user can see on Discord; only their events are listed. */
  channels: LogChannelName[];
}

export interface MemberMatch {
  id: string;
  name: string;
  display_name: string;
  avatar: string;
}

export interface WeekStats {
  start: string;
  cases: Partial<Record<CaseAction, number>>;
  /** Null when the user cannot read the member log on Discord. */
  joins: number | null;
  leaves: number | null;
  rules_accepted: number;
  check_ins: number;
}

export interface Stats {
  days: number;
  since: string;
  until: string;
  cases: Partial<Record<CaseAction, number>>;
  /** Null when the user cannot read the member log on Discord. */
  joins: number | null;
  leaves: number | null;
  rules_accepted: number;
  events: { held: number; cancelled: number; signups: number; check_ins: number };
  weeks: WeekStats[];
}

interface PageQuery {
  page?: number;
  page_size?: number;
  /** ISO 8601, inclusive. */
  since?: string | undefined;
  /** ISO 8601, exclusive. */
  until?: string | undefined;
}

export interface CaseQuery extends PageQuery {
  user_id?: string;
  moderator_id?: string;
  /** Empty for all types. */
  action?: CaseAction | "";
}

export interface LogQuery extends PageQuery {
  kind?: string;
  /** Empty for all channels. */
  log_channel?: LogChannelName | "";
  subject_id?: string;
  actor_id?: string;
  text?: string;
}

/** `path` with the non-empty values of `query` as parameters. */
export function withQuery(path: string, query: object): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value !== undefined && value !== null && value !== "") params.set(key, String(value));
  }
  const text = params.toString();
  return text ? `${path}?${text}` : path;
}

export const fetchCases = (client: ApiClient, query: CaseQuery) =>
  client.get<Page<ModCase>>(withQuery("/api/cases", query));

export const fetchCase = (client: ApiClient, id: number) =>
  client.get<ModCase>(`/api/cases/${id}`);

export const editCaseReason = (client: ApiClient, id: number, reason: string) =>
  client.patch<ModCase>(`/api/cases/${id}/reason`, { reason });

export const searchMembers = (client: ApiClient, query: string) =>
  client.get<{ members: MemberMatch[] }>(withQuery("/api/members", { query }));

export const fetchLogs = (client: ApiClient, query: LogQuery) =>
  client.get<LogPage>(withQuery("/api/logs", query));

export const fetchStats = (client: ApiClient, days: number) =>
  client.get<Stats>(withQuery("/api/stats", { days }));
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
