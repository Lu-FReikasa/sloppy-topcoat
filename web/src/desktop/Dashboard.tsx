import { useMemo, useState, type CSSProperties } from "react";
import { useTranslation } from "react-i18next";
import { ModuleView } from "../layout/modules/ModuleView";
import type { ModuleCtx } from "../layout/modules/render";
import type { UiBootstrap, UiModuleInfo, Workspace } from "../layout/types";
import { boardGrid, boardRegions, type BoardView } from "./dashboardGrid";
import { programCode, programHue, programPaper, programTitle, viewTitle } from "./programs";
import type { ThemeManifest } from "./theme";

interface Props {
  theme: ThemeManifest;
  programs: readonly Workspace[];
  modules: Map<string, UiModuleInfo>;
  ctx: ModuleCtx;
  boot: UiBootstrap | null;
  /** Opens the view's program in a window of its own (over the dashboard), on that view. */
  onOpen: (view: BoardView) => void;
  /** A program is drawn over the dashboard: the grid stays mounted, out of reach. */
  covered: boolean;
  style?: CSSProperties;
}

/** The dashboard engine (D113, #41): the theme's regions as a CSS grid, each with the views the
 *  theme places in it. A region with several views shows one at a time and a row to switch them,
 *  like a program's navigation; its title bar opens the view's program as a window. */
export function Dashboard({ theme, programs, modules, ctx, boot, onOpen, covered, style }: Props) {
  const { t } = useTranslation();
  const regions = useMemo(() => boardRegions(theme, programs, modules), [theme, programs, modules]);
  const grid = useMemo(() => boardGrid(theme), [theme]);
  // the view each region shows, by its place in the region's list (not saved: the first on load)
  const [picked, setPicked] = useState<Record<string, number>>({});
  const filled = regions.filter((r) => r.views.length > 0);
  const gridStyle: CSSProperties = grid
    ? {
        gridTemplateAreas: grid.areas,
        ...(grid.columns ? { gridTemplateColumns: grid.columns } : {}),
        ...(grid.rows ? { gridTemplateRows: grid.rows } : {}),
      }
    : {};
  return (
    <div
      className={`dt-dashboard${grid ? "" : " dt-dashboard-stacked"}`}
      style={{ ...style, ...gridStyle }}
      aria-label={t("desktop.dashboard.label")}
      role="region"
      inert={covered || undefined}
      aria-hidden={covered || undefined}
    >
      {filled.length === 0 && (
        <div className="dt-empty">
          <p>{t("desktop.dashboard.empty")}</p>
        </div>
      )}
      {filled.map((region) => {
        const index = Math.min(picked[region.name] ?? 0, region.views.length - 1);
        const view = region.views[index] ?? region.views[0];
        if (!view) return null;
        const program = programs.find((p) => p.key === view.program);
        if (!program) return null;
        const title = programTitle(program, t);
        const name = viewTitle(view.module, t);
        return (
          <section
            key={region.name}
            className="dt-program dt-pane"
            style={{
              ...(grid ? { gridArea: region.name } : {}),
              ["--pg-hue" as string]: String(programHue(program.key)),
              ["--rot" as string]: "0deg",
              ["--tape" as string]: "0deg",
            }}
            aria-label={`${name} · ${title}`}
            data-region={region.name}
            data-board-program={program.key}
            data-paper={programPaper(program.key)}
          >
            <header className="dt-titlebar">
              <span className="dt-lamp" aria-hidden="true" />
              <span className="dt-code" aria-hidden="true">
                {programCode(program.key)}
              </span>
              <span className="dt-title">
                <span className="dt-icon" aria-hidden="true">
                  {program.icon}
                </span>{" "}
                {name} <span className="dt-pane-program">· {title}</span>
              </span>
              <span className="dt-titlebar-buttons">
                <button
                  type="button"
                  className="dt-pane-open"
                  onClick={() => onOpen(view)}
                  aria-label={t("desktop.dashboard.open", { view: name, program: title })}
                  title={t("desktop.dashboard.open", { view: name, program: title })}
                >
                  ↗
                </button>
              </span>
            </header>
            <div className="dt-program-body">
              {region.views.length > 1 && (
                <nav className="dt-nav" aria-label={t("desktop.dashboard.views", { region: name })}>
                  {region.views.map((v, i) => {
                    const p = programs.find((x) => x.key === v.program);
                    const label = viewTitle(v.module, t);
                    return (
                      <button
                        key={`${v.program}:${v.module}`}
                        type="button"
                        aria-current={i === index ? "page" : undefined}
                        title={p ? `${label} · ${programTitle(p, t)}` : label}
                        onClick={() => setPicked((all) => ({ ...all, [region.name]: i }))}
                      >
                        {label}
                      </button>
                    );
                  })}
                </nav>
              )}
              <div className="dt-view">
                <ModuleView
                  key={`${view.program}:${view.module}`}
                  win={{
                    id: `board:${region.name}:${view.program}:${view.module}`,
                    module: view.module,
                    docked: false,
                    props: {},
                  }}
                  ctx={ctx}
                  winCtx={{ workspace: view.program, boot }}
                  info={modules.get(view.module)}
                />
              </div>
            </div>
          </section>
        );
      })}
    </div>
  );
}
