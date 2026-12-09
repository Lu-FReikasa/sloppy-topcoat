// The entries of the command palette: the programs and their views, the documents, the actions
// (Desktop.tsx; moved here for #510).
import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import type { useUi } from "../layout/useUi";
import type { UiBootstrap, UiModuleInfo, Workspace } from "../layout/types";
import { SETTINGS } from "../settings/registry";
import { clientConfig } from "./client";
import type { PaletteEntry } from "./CommandPalette";
import { navViews, programTitle, viewTitle } from "./programs";
import { openProgram, setView, TAB_OF, viewFor, type DesktopState } from "./state";
import { allThemes } from "./theme";

export interface PaletteDeps {
  programs: Workspace[];
  modules: Map<string, UiModuleInfo>;
  isAdmin: boolean;
  boot: UiBootstrap | null;
  hasSettings: boolean;
  /** The program in front. */
  focus: string | null;
  change: (next: (s: DesktopState) => DesktopState, lazy?: boolean) => void;
  setPrefs: ReturnType<typeof useUi>["setPrefs"];
  setAddNode: (open: boolean) => void;
  callTalk: (key: string) => void;
  nestKeys: boolean;
  nestStep: (go: "in" | "out" | "all") => void;
  onLogout: () => void;
}

export function usePaletteEntries({
  programs,
  modules,
  isAdmin,
  boot,
  hasSettings,
  focus,
  change,
  setPrefs,
  setAddNode,
  callTalk,
  nestKeys,
  nestStep,
  onLogout,
}: PaletteDeps): PaletteEntry[] {
  const { t } = useTranslation();
  return useMemo<PaletteEntry[]>(() => {
    const out: PaletteEntry[] = [];
    for (const p of programs) {
      const title = programTitle(p, t);
      out.push({
        id: `p-${p.key}`,
        label: title,
        hint: t("desktop.program"),
        run: () => change((s) => openProgram(s, p.key)),
      });
      for (const m of navViews(p, modules)) {
        out.push({
          id: `v-${p.key}-${m}`,
          label: viewTitle(m, t),
          hint: title,
          run: () => change((s) => setView(s, p.key, { module: m, props: {} })),
        });
        // the pages that are a tab of this view are found by their own name
        for (const [tab, home] of Object.entries(TAB_OF)) {
          if (home.module !== m || !(modules.get(tab)?.allowed ?? false)) continue;
          out.push({
            id: `v-${p.key}-${tab}`,
            label: viewTitle(tab, t),
            hint: title,
            run: () => change((s) => setView(s, p.key, viewFor(tab, {}))),
          });
        }
      }
    }
    // every option of Settings by its name: "temperatur" jumps to it (phase 4)
    if (hasSettings) {
      const settingsTitle = t("workspace.settings");
      const inClient = clientConfig() !== null;
      for (const e of SETTINGS) {
        if ((e.section === "client" && !inClient) || (e.id === "shell" && inClient)) continue;
        out.push({
          id: `s-${e.id}`,
          label: t(`settingsApp.item.${e.id}`),
          hint: `${settingsTitle} › ${t(`settingsApp.section.${e.section}`)}`,
          words: e.words,
          quiet: true,
          run: () =>
            change((s) => setView(s, "settings", { module: "page.settings", props: { section: e.section, focus: e.id } })),
        });
      }
    }
    for (const th of allThemes(boot?.themes ?? [])) {
      out.push({
        id: `t-${th.key}`,
        label: th.name,
        hint: t("desktop.look"),
        run: () => void setPrefs({ look: th.key }),
      });
    }
    if (isAdmin)
      out.push({
        id: "a-add-node",
        label: t("header.addNode"),
        hint: t("desktop.action"),
        run: () => setAddNode(true),
      });
    // the assistant to the window in front (AltGr+C), for whoever does not know the key
    if (focus) {
      const front = focus;
       
      out.push({
        id: "a-clipper",
        label: t("figure.dock.call"),
        hint: t("desktop.action"),
        words: "clipper assistent assistant figur figure chat fragen ask altgr",
        run: () => callTalk(front),
      });
    }
    if (nestKeys) {
      const words = "nest zoom ebene level gruppe group";
      for (const [id, go] of [["zoomIn", "in"], ["zoomOut", "out"], ["overview", "all"]] as const)
         
        out.push({ id: `n-${id}`, label: t(`desktop.nest.${id}`), hint: t("desktop.action"), words, run: () => nestStep(go) });
    }
    out.push({
      id: "a-logout",
      label: t("header.logout"),
      hint: t("desktop.action"),
      run: onLogout,
    });
    return out;
  }, [programs, modules, isAdmin, t, change, onLogout, boot, setPrefs, hasSettings, focus, callTalk, nestKeys, nestStep, setAddNode]);
}
