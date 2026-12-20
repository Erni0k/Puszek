import type { CaseAction, LogChannelName } from "./api/client";

export const ACTION_LABELS: Record<CaseAction, string> = {
  warn: "Warning",
  timeout: "Timeout",
  untimeout: "Timeout removed",
  kick: "Kick",
  ban: "Ban",
  unban: "Unban",
  softban: "Softban",
  note: "Note",
};

export const CASE_ACTIONS = Object.keys(ACTION_LABELS) as CaseAction[];

export const LOG_CHANNEL_LABELS: Record<LogChannelName, string> = {
  message_log: "Message log",
  member_log: "Member log",
  server_log: "Server log",
  mod_log: "Moderation log",
};

/** The same limits as `/case edit` and the "Edit reason" form. */
export const reasonLimit = (action: CaseAction) => (action === "note" ? 1000 : 500);

/** Start of a local `YYYY-MM-DD` day as ISO 8601; `days` moves it, e.g. 1 for the next day. */
export function dayStart(day: string, days = 0): string | undefined {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return undefined;
  const date = new Date(`${day}T00:00:00`);
  if (Number.isNaN(date.getTime())) return undefined;
  date.setDate(date.getDate() + days);
  return date.toISOString();
}

/** A date range from two `<input type="date">` values; `to` is inclusive. */
export function dayRange(from: string, to: string) {
  return { since: dayStart(from), until: dayStart(to, 1) };
}
