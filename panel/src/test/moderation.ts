import type { LogEvent, ModCase, Stats } from "../api/client";

export function makeCase(overrides: Partial<ModCase> = {}): ModCase {
  return {
    id: 7,
    action: "warn",
    user_id: "111111111111111111",
    user_name: "alice",
    moderator_id: "222222222222222222",
    moderator_name: "Mod",
    reason: "spam",
    duration_seconds: null,
    dm_sent: true,
    automatic: false,
    created_at: "2026-12-01T10:00:00Z",
    edited_by: null,
    edited_at: null,
    ...overrides,
  };
}

export function makeLogEvent(overrides: Partial<LogEvent> = {}): LogEvent {
  return {
    id: 1,
    kind: "message_delete",
    log_channel: "message_log",
    channel_id: "333",
    subject_id: "111111111111111111",
    actor_id: null,
    content: "Message deleted\nhello",
    created_at: "2026-12-01T10:00:00Z",
    ...overrides,
  };
}

export function makeStats(overrides: Partial<Stats> = {}): Stats {
  return {
    days: 30,
    since: "2026-11-20T12:00:00Z",
    until: "2026-12-20T12:00:00Z",
    cases: { ban: 1, warn: 3 },
    joins: 12,
    leaves: 4,
    rules_accepted: 9,
    events: { held: 2, cancelled: 1, signups: 15, check_ins: 11 },
    weeks: [
      {
        start: "2026-12-06T12:00:00Z",
        cases: { warn: 1 },
        joins: 5,
        leaves: 1,
        rules_accepted: 4,
        check_ins: 6,
      },
      {
        start: "2026-12-13T12:00:00Z",
        cases: { ban: 1, warn: 2 },
        joins: 7,
        leaves: 3,
        rules_accepted: 5,
        check_ins: 5,
      },
    ],
    ...overrides,
  };
}
