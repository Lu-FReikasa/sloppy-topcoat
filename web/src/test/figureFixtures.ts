/** The figure the hub ships (Clipper, #20), as `GET /api/ui/plugins` offers it: the web tests
 *  draw the real data, not a copy of it. Read at run time, not imported: the image's web build
 *  (hub/Dockerfile) type-checks `src` without the hub's files. */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { figuresOf, type FigureData } from "../persona/figures";

// the tests run in web/ (vitest's root)
const SHIPPED = join(process.cwd(), "..", "hub", "src", "topcoat_hub", "plugin_data", "clipper.json");

export const CLIPPER_MANIFEST: Record<string, unknown> = JSON.parse(readFileSync(SHIPPED, "utf8")) as Record<
  string,
  unknown
>;

export const CLIPPER: FigureData = figuresOf([CLIPPER_MANIFEST])[0] as FigureData;

/** The route of the fake hub that offers Clipper. */
export const offersClipper = { "GET /api/ui/plugins": { plugins: [CLIPPER_MANIFEST] } };
