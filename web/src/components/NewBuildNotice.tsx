import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { usePoll } from "../data/usePoll";
import { reloadGui } from "../layout/modules/lazyPage";
import { otherBuild } from "../newBuild";

const EVERY_MS = 5 * 60_000;

/** Offers to load the GUI again once the hub serves another build; never does it by itself, so
 *  nothing typed is lost unasked. "Later" puts the offer away until the next build: it lies over
 *  the windows' buttons, and someone in the middle of a text must get at them. `tick` changes when
 *  the stream to the hub (re)opens, which is what an update of the hub causes (and when the
 *  interface data changes). */
export function NewBuildNotice({ tick }: { tick?: number }) {
  const { t } = useTranslation();
  const [build, setBuild] = useState<string | null>(null);
  const [putAway, setPutAway] = useState<string | null>(null);

  const look = useCallback(async () => {
    const other = await otherBuild();
    // null takes the offer back: the hub went back to the build this page runs
    if (other !== undefined) setBuild(other);
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- look() sets the state after an await
    void look();
  }, [look, tick]);
  // a hidden page asks nothing (#624) and looks again as soon as it shows
  usePoll(look, EVERY_MS);

  if (build === null || build === putAway) return null;
  return (
    <div className="new-build" role="status">
      <span>{t("newBuild.text")}</span>
      <span className="new-build-acts">
        <button type="button" onClick={reloadGui}>
          {t("newBuild.reload")}
        </button>
        <button type="button" onClick={() => setPutAway(build)}>
          {t("newBuild.later")}
        </button>
      </span>
    </div>
  );
}
