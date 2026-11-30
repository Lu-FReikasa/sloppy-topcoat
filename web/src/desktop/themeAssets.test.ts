import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { cssProblems } from "./theme";
import { assetIds, useThemeAssets, withAssets } from "./themeAssets";

const A = "0123456789abcdef0123456789abcdef";
const B = "fedcba9876543210fedcba9876543210";

describe("the images of a theme (D114)", () => {
  it("are named as asset:<id> or by the hub's address, each once", () => {
    const css = `.a { background: url(asset:${A}); } .b { background: url("/api/ui/assets/${B}"); } .c { background: url(asset:${A}); }`;
    expect(cssProblems(css)).toEqual([]);
    expect(assetIds(css)).toEqual([A, B]);
    expect(withAssets(css, new Map([[A, "blob:x"]]))).toBe(
      `.a { background: url(blob:x); } .b { background: url("data:,"); } .c { background: url(blob:x); }`,
    );
  });

  it("are put in only inside url(, so the browser reads the sheet as safeCss checked it", () => {
    const { cases } = JSON.parse(readFileSync(resolve(process.cwd(), "../proto/ui/theme-css-cases.json"), "utf8")) as {
      cases: { css: string; ok: boolean }[];
    };
    for (const { css, ok } of cases) {
      if (!ok) continue;
      const urls = new Map(assetIds(css).map((id) => [id, "data:image/png,x"] as const));
      expect(cssProblems(withAssets(css, urls)), css).toEqual([]);
    }
    expect(withAssets(`/*x*/api/ui/assets/${A}*/ .a{background:URL( '/api/ui/assets/${A}')}`, new Map([[A, "blob:a"]]))).toBe(
      `/*x*/api/ui/assets/${A}*/ .a{background:URL( 'blob:a')}`,
    );
  });

  it("are loaded with the token and put into the sheet; a sheet without images stays as it is", async () => {
    const themeAsset = vi.fn(async (id: string) => (id === A ? "blob:a" : Promise.reject(new Error("gone"))));
    const css = `.a { background: url(/api/ui/assets/${A}); } .b { background: url(/api/ui/assets/${B}); }`;
    const api = { themeAsset };
    const { result } = renderHook(() => useThemeAssets(api, css));
    expect(result.current).toContain("data:,");
    await waitFor(() => expect(result.current).toContain("url(blob:a)"));
    expect(result.current).toContain(`.b { background: url(data:,); }`);
    expect(themeAsset).toHaveBeenCalledTimes(2);
    const plain = renderHook(() => useThemeAssets(api, ".a { color: red; }"));
    expect(plain.result.current).toBe(".a { color: red; }");
  });
});
