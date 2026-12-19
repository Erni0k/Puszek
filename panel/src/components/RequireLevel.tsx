import type { ReactNode } from "react";
import type { Level } from "../api/client";
import { useSession } from "../api/context";
import { hasLevel } from "../levels";
import { NoAccessMessage } from "../pages/NoAccessPage";

export function RequireLevel({ level, children }: { level: Level; children: ReactNode }) {
  const me = useSession();
  return hasLevel(me.level, level) ? children : <NoAccessMessage />;
}
