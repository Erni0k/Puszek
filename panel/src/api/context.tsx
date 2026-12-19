import { createContext, useContext, type ReactNode } from "react";
import type { ApiClient, Me } from "./client";

const ApiContext = createContext<ApiClient | null>(null);
const SessionContext = createContext<Me | null>(null);

export function ApiProvider({ client, children }: { client: ApiClient; children: ReactNode }) {
  return <ApiContext value={client}>{children}</ApiContext>;
}

export function useApi(): ApiClient {
  const client = useContext(ApiContext);
  if (client === null) throw new Error("useApi needs an ApiProvider");
  return client;
}

export function SessionProvider({ me, children }: { me: Me; children: ReactNode }) {
  return <SessionContext value={me}>{children}</SessionContext>;
}

/** The logged-in user. Only for pages inside the layout. */
export function useSession(): Me {
  const me = useContext(SessionContext);
  if (me === null) throw new Error("useSession needs a SessionProvider");
  return me;
}
