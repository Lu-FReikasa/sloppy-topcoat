// The film of the animations a fix changes (D158): the pictures the workshop browser took of the
// fix's branch, played here so that the person sees them move before the roll-out. The pictures are
// PNG data; nothing the draft wrote runs in this page.
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { reducedMotion } from "../motion";
import type { FixFilmData } from "./types";

const POLL = 3000;
const SPEEDS = [0.25, 0.5, 1, 2];

export function FixFilm({
  id,
  running,
  load,
}: {
  id: string;
  /** The fix is still being tested: a film may yet appear. */
  running: boolean;
  load: (id: string) => Promise<FixFilmData>;
}) {
  const [film, setFilm] = useState<FixFilmData | null>(null);
  useEffect(() => {
    let gone = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ask = () => {
      load(id)
        .then((data) => {
          if (gone) return;
          setFilm(data);
          if (data.state === "filming" || (!data.state && running)) timer = setTimeout(ask, POLL);
        })
        .catch(() => undefined); // the fix row stands without its film
    };
    ask();
    return () => {
      gone = true;
      clearTimeout(timer);
    };
  }, [id, running, load]);
  const { t } = useTranslation();
  if (!film?.state) return null;
  return (
    <div data-testid="fix-film">
      {film.state === "filming" && <p className="small muted">{t("issues.film.recording")}</p>}
      {film.note && (
        <p className="small muted">
          {t("issues.film.problem")} {film.note}
        </p>
      )}
      {film.scenes.map((s) => (
        <Player key={s.scene} name={s.scene} frames={s.frames} ms={s.step_ms} />
      ))}
    </div>
  );
}

function Player({ name, frames, ms }: { name: string; frames: string[]; ms: number }) {
  const { t } = useTranslation();
  const [at, setAt] = useState(0);
  const [playing, setPlaying] = useState(() => !reducedMotion());
  const [speed, setSpeed] = useState(1);
  useEffect(() => {
    if (!playing || frames.length < 2) return;
    const timer = setInterval(() => setAt((n) => (n + 1) % frames.length), ms / speed);
    return () => clearInterval(timer);
  }, [playing, speed, ms, frames.length]);
  const n = Math.min(at, frames.length - 1);
  return (
    <figure className="fix-film">
      <img src={`data:image/png;base64,${frames[n] ?? ""}`} alt={t("issues.film.alt", { name })} />
      <figcaption className="small">
        <code>{name}</code>
        <button type="button" onClick={() => setPlaying((p) => !p)}>
          {t(playing ? "issues.film.pause" : "issues.film.play")}
        </button>
        <label>
          {t("issues.film.speed")}{" "}
          <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>
            {SPEEDS.map((s) => (
              <option key={s} value={s}>
                {s}×
              </option>
            ))}
          </select>
        </label>
        <input
          type="range"
          min={0}
          max={frames.length - 1}
          value={n}
          aria-label={t("issues.film.frame")}
          onChange={(e) => {
            setPlaying(false);
            setAt(Number(e.target.value));
          }}
        />
      </figcaption>
    </figure>
  );
}
