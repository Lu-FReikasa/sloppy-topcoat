import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { useTabList } from "../components/useTabList";
import { StorageView } from "../storage/StorageView";
import type { NodeSummary } from "../types";
import { MachineFiles } from "./MachineFiles";
import { PLACE_EVENT } from "./place";

/** Homelab › Files on nodes: reading the saved folders, and what takes up the space (D161). */
export function FilesOnNodes(props: {
  api: ApiClient;
  nodes: NodeSummary[];
  refreshNodes?: () => void;
}) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<"files" | "usage">("files");
  const tabs = useTabList();
  // a card that opens a place in a file lands on the files, never on the disk usage
  useEffect(() => {
    const show = () => setTab("files");
    window.addEventListener(PLACE_EVENT, show);
    return () => window.removeEventListener(PLACE_EVENT, show);
  }, []);
  return (
    <>
      <div className="storage-tabs" role="tablist" {...tabs}>
        {(["files", "usage"] as const).map((k) => (
          <button
            key={k}
            type="button"
            role="tab"
            aria-selected={tab === k}
            className={tab === k ? "primary" : ""}
            onClick={() => setTab(k)}
          >
            {t(`storage.tab.${k}`)}
          </button>
        ))}
      </div>
      {tab === "files" ? (
        <MachineFiles api={props.api} nodes={props.nodes} />
      ) : (
        <StorageView {...props} />
      )}
    </>
  );
}
