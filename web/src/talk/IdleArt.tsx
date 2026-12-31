import { useEffect, useRef, useState } from "react";
import { reducedMotion } from "../motion";
import { boxed, COLS, pickScene, ROWS, type IdleScene } from "./idleScenes";

/** The scene shown last in this page: the next empty chat gets another one. */
let last: string | null = null;

function another(): IdleScene {
  const scene = pickScene(last);
  last = scene.name;
  return scene;
}

/** What the empty chat window shows while nothing is going on: one of several small films, another
 *  one each time a chat opens. It is decoration: hidden from screen readers, and a still picture when
 *  the person asked their system for less motion. The pictures are written into the element without
 *  drawing the page again; all have the same size, so the text below stays where it is. */
export function IdleArt({ scene }: { scene?: IdleScene }) {
  const [shown] = useState(() => scene ?? another());
  const place = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const film = shown.start(Math.random);
    const draw = () => {
      if (place.current) place.current.textContent = boxed(film(), shown.cols ?? COLS, shown.rows ?? ROWS).join("\n");
    };
    draw();
    if (reducedMotion()) return;
    const timer = setInterval(() => {
      if (document.visibilityState !== "hidden") draw();
    }, shown.ms);
    return () => clearInterval(timer);
  }, [shown]);
  return <pre ref={place} className="idle-art" aria-hidden="true" data-testid="idle-art" data-scene={shown.name} data-cols={shown.cols ?? COLS} data-rows={shown.rows ?? ROWS} />;
}
