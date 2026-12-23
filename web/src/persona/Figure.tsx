import type { CSSProperties, ReactElement } from "react";
import { useTranslation } from "react-i18next";
import "./clipper.css";
import { lineOf, queueLineOf, type FigureData, type FigureLayer, type FigureSprite, type Mood } from "./figures";

export { moodOf, ticketNumber } from "./figures";

/** How many clips ahead in the queue are drawn at most. */
const LINE_SHOWN = 5;

interface Run {
  readonly group: string | undefined;
  readonly layers: readonly FigureLayer[];
}

/** The layers in runs: one run per layer, one per sequence of layers of the same group. */
function runsOf(layers: readonly FigureLayer[]): Run[] {
  return layers.reduce<Run[]>((runs, l) => {
    const last = runs[runs.length - 1];
    return l.group && last?.group === l.group
      ? [...runs.slice(0, -1), { group: l.group, layers: [...last.layers, l] }]
      : [...runs, { group: l.group, layers: [l] }];
  }, []);
}

/** The layers in their order, the layers of one group (what the figure holds) in one `<g>`. */
function layersOf(layers: readonly FigureLayer[]): ReactElement[] {
  const path = (l: FigureLayer, key: string) => <path key={key} className={`clip-${l.id}`} d={l.d} fill={l.fill} />;
  return runsOf(layers).map((run, i) =>
    run.group ? (
      <g key={`g${i}`} className={`clip-${run.group}`}>
        {run.layers.map((l, j) => path(l, `${i}.${j}`))}
      </g>
    ) : (
      path(run.layers[0] as FigureLayer, `${i}`)
    ),
  );
}

/** A figure from a sprite sheet (#38): the row of the mood, its frames played in steps. Until the
 *  image is loaded the place stays empty. */
function SpriteSheet({ figure, sprite, mood }: { figure: FigureData; sprite: FigureSprite; mood: Mood }) {
  const { row, count } = sprite.moods[mood];
  const style = {
    width: figure.width,
    height: figure.height,
    backgroundImage: sprite.url ? `url("${sprite.url}")` : "none",
    ["--sprite-w" as string]: `${figure.width}px`,
    ["--sprite-wn" as string]: String(figure.width),
    ["--sprite-hn" as string]: String(figure.height),
    ["--sprite-y" as string]: `${-row * figure.height}px`,
    ["--sprite-frames" as string]: String(count),
    ["--sprite-ms" as string]: `${Math.round((count * 1000) / sprite.fps)}ms`,
  } as CSSProperties;
  // the body moves per mood (a shrug, a rock) around the frames, which play on their own
  return (
    <span className="clip-body clip-sprite-body" aria-hidden="true">
      <span className="clip-sprite" data-row={row} style={style} />
    </span>
  );
}

/** The one generic figure renderer (#20): draws whatever figure a data plug-in brings, as pixel
 *  layers in one SVG whose parts (lids, pupils, what it holds, ember, smoke) the stylesheet moves
 *  per mood; with less motion asked for by the system it stands still. Its lines come with the
 *  figure, in the person's language. */
export function Figure({
  figure,
  mood,
  seed,
  app,
  burn,
  queue,
  act,
}: {
  figure: FigureData;
  mood: Mood;
  seed: number;
  /** The application it works for: what it holds and how that moves (the desktop plan, 6.3). */
  app?: string;
  /** How far the work is (0..1): what it holds burns down with it (6.3a). */
  burn?: number | null;
  /** Waiting in the queue: its ticket and how many are ahead (6.3a). */
  queue?: { number: number; ahead: number } | null;
  /** What it does in a live talk: waits for a word, hears one, says one (voice/doing.ts). */
  act?: "listening" | "hearing" | "speaking";
}) {
  const { t, i18n } = useTranslation();
  const lang = i18n.language ?? "en";
  const line = queue ? queueLineOf(figure, seed, queue.number, lang) : lineOf(figure, mood, seed, lang);
  const style = typeof burn === "number" ? ({ ["--burn" as string]: String(Math.min(1, Math.max(0, burn))) } as CSSProperties) : undefined;
  const prop = app ? (figure.props[app] ?? figure.props.chat) : undefined;
  return (
    <figure
      className={`clipper clip-${mood}${app ? ` clip-app-${app}` : ""}${queue ? " clip-queued" : ""}${typeof burn === "number" ? " clip-burning" : ""}${act ? ` clip-voice-${act}` : ""}`}
      data-mood={mood}
      data-figure={figure.plugin}
      aria-label={t("figure.name")}
      style={style}
    >
      <p className="clipper-say" role="status">
        {line}
      </p>
      {queue && (
        <span className="clipper-ticket" data-testid="clipper-ticket">
          <b>{t("figure.ticket", { n: queue.number })}</b>
          <small>{t("figure.ahead", { count: queue.ahead })}</small>
          <span className="clipper-line" aria-hidden="true">
            {Array.from({ length: Math.min(queue.ahead, LINE_SHOWN) }, (_, i) => (
              <i key={i} />
            ))}
          </span>
        </span>
      )}
      {prop && (
        <span className="clipper-prop" aria-hidden="true">
          {prop}
        </span>
      )}
      {figure.sprite ? (
        <SpriteSheet figure={figure} sprite={figure.sprite} mood={mood} />
      ) : (
        <svg
          viewBox={`0 0 ${figure.width} ${figure.height}`}
          width={figure.width}
          height={figure.height}
          shapeRendering="crispEdges"
          aria-hidden="true"
        >
          <g className="clip-body">{layersOf(figure.layers)}</g>
        </svg>
      )}
    </figure>
  );
}
