import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import type { OverviewCount } from "./types";
import { useWaitingCount } from "./useOverview";

/** The number of things that wait, and a dot while a failure or a reminder was not seen yet;
 *  nothing when there is neither. */
export function WaitingMarks({ waiting, notices }: OverviewCount) {
  const { t } = useTranslation();
  if (!(waiting > 0 || notices > 0)) return null;
  const unseen = t("home.noticesUnseen");
  return (
    <span className="nav-marks">
      {waiting > 0 && <span className="nav-badge">{waiting}</span>}
      {notices > 0 && <span className="nav-dot" role="img" aria-label={unseen} title={unseen} />}
    </span>
  );
}

/** The marks beside "Overview" in a program's own navigation. */
export function WaitingBadge({ api, tick }: { api: ApiClient; tick: number }) {
  return <WaitingMarks {...useWaitingCount(api, tick)} />;
}
