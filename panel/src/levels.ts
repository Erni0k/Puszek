import type { Level } from "./api/client";

const RANK: Record<Level, number> = { moderator: 1, admin: 2 };

export function hasLevel(level: Level, required: Level): boolean {
  return RANK[level] >= RANK[required];
}
