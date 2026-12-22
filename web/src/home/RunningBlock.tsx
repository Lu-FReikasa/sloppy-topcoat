import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { Block } from "./Block";
import { RunningList, useStop } from "./RunningList";
import type { MachineLine, RunningItem } from "./types";

/** What runs now, on the Overview: the work itself, never a status somebody set. */
export function RunningBlock({
  api,
  items,
  onChanged,
}: {
  api: ApiClient;
  items: readonly RunningItem[];
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const { stopping, stop, problem } = useStop(api, onChanged);
  return (
    <Block title={t("home.running")} count={items.length}>
      {problem}
      <RunningList items={items} stopping={stopping} onStop={stop} />
    </Block>
  );
}

/** One slim line per compute node: its state, the models it holds, whether it works now. */
export function MachineLines({ machines }: { machines: readonly MachineLine[] }) {
  const { t } = useTranslation();
  if (machines.length === 0) return null;
  return (
    <ul className="home-machines" aria-label={t("home.machines")}>
      {machines.map((m) => (
        <li key={m.name}>
          <strong>{m.name}</strong> {m.busy ? t("home.machineBusy") : t(`state.${m.state}`)}
          {m.state !== "offline" && ` · ${m.models.join(", ") || t("home.noModel")}`}
        </li>
      ))}
    </ul>
  );
}
