// Write proto/ui/gui-map.json, or check it with --check (lib/gui-map.mjs says how it is made).
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createServer } from "vite";
import { buildGuiMap, renderGuiMap } from "./lib/gui-map.mjs";

const web = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const target = path.join(web, "../proto/ui/gui-map.json");

// the registry is TypeScript: vite loads it as the web build does
const vite = await createServer({
  root: web,
  configFile: false,
  logLevel: "error",
  server: { middlewareMode: true, watch: null },
  optimizeDeps: { noDiscovery: true },
  appType: "custom",
});
let text;
try {
  const { guiMapInput } = await vite.ssrLoadModule("/src/layout/modules/guiMapInput.ts");
  text = renderGuiMap(buildGuiMap({ src: path.join(web, "src"), ...guiMapInput() }));
} finally {
  await vite.close();
}
if (process.argv.includes("--check")) {
  const now = fs.existsSync(target) ? fs.readFileSync(target, "utf8").replace(/\r\n/g, "\n") : "";
  if (now !== text) {
    console.error("proto/ui/gui-map.json is out of date: run `npm run gui-map` in web/ and commit it");
    process.exit(1);
  }
} else {
  fs.writeFileSync(target, text);
  const { views } = JSON.parse(text);
  console.log(`${views.length} views, ${views.reduce((n, v) => n + (v.controls?.length ?? 0), 0)} controls`);
}
