import type { ApiClient } from "../api/client";
import { useWaitingCount } from "./useOverview";

/** The number of things that wait, beside "Overview" in a navigation; nothing when none does. */
export function WaitingBadge({ api, tick }: { api: ApiClient; tick: number }) {
  const count = useWaitingCount(api, tick);
  return count > 0 ? <span className="nav-badge">{count}</span> : null;
}
