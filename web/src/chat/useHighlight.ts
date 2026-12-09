// The code highlighting loads on first use (#886): it is a chunk of its own, so the GUI's first
// paint does without the grammars. Until it is there a code block shows as plain text, then every
// Markdown on screen draws again with the colours.
import { useEffect, useState } from "react";
import type { Options } from "react-markdown";

type Plugins = NonNullable<Options["rehypePlugins"]>;

const NONE: Plugins = [];
let loaded: Plugins | null = null;
let loading: Promise<Plugins> | null = null;

async function loadHighlight(): Promise<Plugins> {
  if (!loading) {
    loading = import("./highlight").then(
      (m) => (loaded = m.highlightPlugins),
      (): Plugins => {
        loading = null; // a failed fetch is tried again by the next Markdown drawn
        return NONE;
      },
    );
  }
  return loading;
}

/** The rehype plugins that colour code: none until the highlighting has loaded. */
export function useHighlight(): Plugins {
  const [plugins, setPlugins] = useState<Plugins>(() => loaded ?? NONE);
  useEffect(() => {
    // no early return when `loaded` is set: it may have arrived between this render and the
    // effect, and only the state update draws this Markdown again (same value: no re-render)
    let alive = true;
    void loadHighlight().then((p) => {
      if (alive && p !== NONE) setPlugins(p);
    });
    return () => {
      alive = false;
    };
  }, []);
  return loaded ?? plugins;
}
