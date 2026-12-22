// What the GUI map (scripts/lib/gui-map.mjs, proto/ui/gui-map.json) takes from the web build as
// data. Used by the generator and its test only.
import { HOME_OF, viewFor } from "../../desktop/state";
import de from "../../i18n/de.json";
import en from "../../i18n/en.json";
import { parseRoute } from "../../route";
import { SETTINGS } from "../../settings/registry";
import { moduleHref, MODULES, routeToModule } from "./meta";

export function guiMapInput() {
  return {
    en,
    de,
    modules: MODULES,
    settings: SETTINGS,
    moduleHref,
    /** Where a view that only a link opens is opened from. */
    homeOf: { ...HOME_OF, "page.document": "page.library" } as Record<string, string>,
    /** The view an address opens, as the shells do it. */
    resolveHome: (href: string) => {
      const to = routeToModule(parseRoute(href));
      return to && viewFor(to.module, to.props);
    },
  };
}
