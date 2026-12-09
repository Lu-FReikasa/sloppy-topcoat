// The windows Clipper is attached to and their talks, and the assistant figure that talks there
// (Desktop.tsx; moved here for #510).
import { useCallback, useEffect, useRef, useState } from "react";
import type { ApiClient } from "../api/client";
import { assistantFigure, useDefaultPersonaKey, useFigures } from "../persona/figures";
import { soloOf, soloTalkOf, type Talk } from "./state";

/** How long the line "no assistant figure is installed" stays (AltGr+C without a figure, #20). */
const NO_FIGURE_MS = 4000;

export function useTalks(api: ApiClient) {
  // the windows Clipper is attached to (AltGr+C on the window in front), with their talk; a solo
  // window brings the talk of the window it was pinned from
  const [talks, setTalks] = useState<Record<string, Talk>>(() => {
    const key = soloOf(window.location.search);
    const talk = soloTalkOf(window.location.search);
    return key && talk ? { [key]: talk } : {};
  });
  const talksNow = useRef(talks);
  useEffect(() => {
    talksNow.current = talks;
  }, [talks]);
  const toggleTalk = useCallback(
    (key: string) =>
      setTalks((all) => {
        if (all[key]) {
          const { [key]: _gone, ...rest } = all;
          return rest;
        }
        return { ...all, [key]: { open: false, conversationId: null } };
      }),
    [],
  );
  // the assistant figure comes with a data plug-in (Clipper first, #20): without one the desktop
  // works, shows no figure, and AltGr+C says so
  // (a talk kept while the figure is switched off comes back with it)
  const figures = useFigures(api);
  const personaKey = useDefaultPersonaKey(api);
  const figure = assistantFigure(figures, personaKey);
  const figureNow = useRef({ figure, loaded: figures !== undefined });
  // talks called before the figures were known: taken back if none comes
  const calledEarly = useRef<string[]>([]);
  const [noFigure, setNoFigure] = useState(false);
  useEffect(() => {
    figureNow.current = { figure, loaded: figures !== undefined };
    if (figures === undefined || calledEarly.current.length === 0) return;
    const early = calledEarly.current;
    calledEarly.current = [];
    if (figure) return;
    setTalks((all) => Object.fromEntries(Object.entries(all).filter(([k]) => !early.includes(k))));
    setNoFigure(true);
  }, [figure, figures]);
  useEffect(() => {
    if (!noFigure) return;
    const gone = window.setTimeout(() => setNoFigure(false), NO_FIGURE_MS);
    return () => window.clearTimeout(gone);
  }, [noFigure]);
  const callTalk = useCallback(
    (key: string) => {
      const { figure: now, loaded } = figureNow.current;
      if (!now && loaded && !talksNow.current[key]) {
        setNoFigure(true);
        return;
      }
      if (!loaded && !talksNow.current[key]) calledEarly.current.push(key);
      toggleTalk(key);
    },
    [toggleTalk],
  );
  const changeTalk = useCallback(
    (key: string, over: Partial<Talk>) => setTalks((all) => (all[key] ? { ...all, [key]: { ...all[key], ...over } } : all)),
    [],
  );
  return { talks, setTalks, talksNow, toggleTalk, callTalk, changeTalk, figure, noFigure };
}
