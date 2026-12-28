import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { usePoll } from "../data/usePoll";
import { reloadGui } from "../layout/modules/lazyPage";
import { hubHasNewBuild } from "../newBuild";

const EVERY_MS = 5 * 60_000;

/** Offers to load the GUI again once the hub serves a newer build; never does it by itself, so
 *  nothing typed is lost. `tick` changes whenever the stream to the hub (re)opens, which is what
 *  an update of the hub causes. */
export function NewBuildNotice({ tick }: { tick?: number }) {
  const { t } = useTranslation();
  const [stale, setStale] = useState(false);

  const look = useCallback(async () => {
    if (await hubHasNewBuild()) setStale(true);
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- look() sets the state after an await
    void look();
  }, [look, tick]);
  // a hidden page asks nothing (#624) and looks again as soon as it shows
  usePoll(look, EVERY_MS, !stale);

  if (!stale) return null;
  return (
    <div className="new-build" role="status">
      <span>{t("newBuild.text")}</span>
      <button type="button" onClick={reloadGui}>
        {t("newBuild.reload")}
      </button>
    </div>
  );
}
