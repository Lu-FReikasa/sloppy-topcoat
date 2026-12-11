import { useTranslation } from "react-i18next";
import { programHue, programTitle } from "../desktop/programs";
import { requestOpen } from "../layout/intent";
import { moduleMeta } from "../layout/modules/meta";
import type { UiModuleInfo, Workspace } from "../layout/types";

interface Props {
  workspaces: readonly Workspace[];
  modules: readonly UiModuleInfo[];
  /** The program this overview belongs to (Start): it is not listed in itself. */
  self: string;
}

/** Start › Anwendungen: every application one click away, as a compact grid of mark + name
 *  (#946 step a: no descriptions, no "New chat" (everything goes through the central chat), no
 *  sub-links; the views are reachable inside the application and through Ctrl+K). */
export function HomePage({ workspaces, modules, self }: Props) {
  const { t } = useTranslation();
  const allowed = new Map(modules.map((m) => [m.id, m.allowed]));
  const open = (w: Workspace) => {
    const first = w.modules.find((id) => {
      const meta = moduleMeta(id);
      return meta !== undefined && !meta.needsProps && (allowed.get(id) ?? false);
    });
    if (first) requestOpen({ module: first, props: {}, program: w.key });
  };
  const apps = workspaces.filter((w) => w.key !== self);
  return (
    <section className="home">
      <h1>{t("home.heading")}</h1>
      <ul className="home-grid">
        {apps.map((w) => (
          <li key={w.key} className="home-card" style={{ ["--pg-hue" as string]: String(programHue(w.key)) }}>
            <button type="button" className="home-open" onClick={() => open(w)}>
              <span className="home-icon" aria-hidden="true">
                {w.icon}
              </span>
              <span className="home-title">{programTitle(w, t)}</span>
            </button>
          </li>
        ))}
      </ul>
      <p className="muted small">{t("home.paletteHint")}</p>
    </section>
  );
}
