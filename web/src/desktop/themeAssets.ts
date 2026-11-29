// The images of a theme (D114): its style sheet names them as `asset:<id>`, the hub serves that as
// its own address (`/api/ui/assets/<id>`), and only the token opens it, which a style sheet cannot
// send. So the page loads each image with the token as a `blob:` URL (allowed by the hub's content
// security policy) and puts that into the sheet after `safeCss` checked it. Until an image is there,
// its place holds an empty image.
import { useEffect, useState } from "react";

const REF = /(?:asset:|\/api\/ui\/assets\/)([0-9a-f]{32})/g;
const EMPTY = "data:,";

/** The ids of the images a (checked) style sheet names. */
export function assetIds(css: string): string[] {
  return [...new Set([...css.matchAll(REF)].map((m) => m[1]!))];
}

/** The sheet with each image's reference replaced by its loaded URL, or an empty image. */
export function withAssets(css: string, urls: ReadonlyMap<string, string>): string {
  return css.replace(REF, (_m, id: string) => urls.get(id) ?? EMPTY);
}

export interface AssetLoader {
  themeAsset(id: string): Promise<string>;
}

/** The style sheet as it is put on the page: its images loaded with the token. `api` must stay the
 *  same object between renders (the client is), or the images are loaded again. */
export function useThemeAssets(api: AssetLoader, css: string): string {
  const key = assetIds(css).sort().join(",");
  const [urls, setUrls] = useState<ReadonlyMap<string, string>>(new Map());
  useEffect(() => {
    const ids = key ? key.split(",") : [];
    if (ids.length === 0) return;
    let live = true;
    const made: string[] = [];
    void Promise.all(
      ids.map(async (id) => {
        try {
          const url = await api.themeAsset(id);
          made.push(url);
          return [id, url] as const;
        } catch {
          return null;
        }
      }),
    ).then((pairs) => {
      if (live) setUrls(new Map(pairs.filter((p): p is readonly [string, string] => p !== null)));
    });
    return () => {
      live = false;
      for (const url of made) URL.revokeObjectURL(url);
    };
  }, [api, key]);
  return key ? withAssets(css, urls) : css;
}
