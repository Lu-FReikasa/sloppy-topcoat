// The entries of the command palette: the programs and their views, the settings, the looks, the actions
// (Desktop.tsx; moved here for #510).
import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import type { useUi } from "../layout/useUi";
import type { UiBootstrap, UiModuleInfo, Workspace } from "../layout/types";
import { SETTINGS, settingLabel, settingOffered, settingProps } from "../settings/registry";
import { clientConfig } from "./client";
import type { PaletteEntry } from "./CommandPalette";
import { navViews, programTitle, viewTitle } from "./programs";
import { openProgram, overlayOf, setView, type DesktopState } from "./state";
import { allThemes } from "./theme";
import { setWindowMode, WINDOW_MODES } from "./windowMode";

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
    const inOverlay = overlayOf(window.location.search);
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
      }
    }
    // every option of Settings by its name: "temperatur" jumps to it (phase 4)
    if (hasSettings) {
      const settingsTitle = t("workspace.settings");
      const inClient = clientConfig() !== null;
      for (const e of SETTINGS) {
        if ((e.section === "client" && !inClient) || (e.id === "shell" && inClient) || !settingOffered(e, modules)) continue;
        out.push({
          id: `s-${e.id}`,
          label: t(settingLabel(e)),
          hint: e.module ? settingsTitle : `${settingsTitle} › ${t(`settingsApp.section.${e.section}`)}`,
          words: e.words,
          quiet: !e.module,
          run: () =>
            change((s) => setView(s, "settings", { module: "page.settings", props: settingProps(e) })),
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
    for (const m of WINDOW_MODES.filter((x) => x !== "free" || inOverlay))
      out.push({
        id: `w-${m}`,
        label: t(`windowMode.${m}`),
        hint: t("windowMode.title"),
        words: "fenster anordnen window arrange",
        run: () => setWindowMode(m),
      });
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
