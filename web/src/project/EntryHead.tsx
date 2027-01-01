import { useTranslation } from "react-i18next";
import type { ProjectNode } from "./types";

/** The head of an opened entry: the way back to the list, where the entry stands, and the entry
 *  before and after it in that list. */
export function EntryHead({
  node,
  nodes,
  akte,
  trail,
  place,
  order,
  onBack,
  onOpen,
}: {
  node: ProjectNode;
  nodes: ProjectNode[];
  akte: string;
  /** Ablage and Akte, outermost first: the way to where the entry stands. */
  trail: string[];
  /** The entry of `order` this one belongs to: itself, or the task whose question it is. */
  place: string;
  /** The ids of the list the entry was opened from, in its order. */
  order: string[];
  onBack: () => void;
  onOpen: (id: string) => void;
}) {
  const { t } = useTranslation();
  const path: ProjectNode[] = [];
  const seen = new Set([node.id]);
  let up = nodes.find((n) => n.id === node.parent_id);
  while (up && !seen.has(up.id)) {
    seen.add(up.id);
    path.unshift(up);
    const parent = up.parent_id;
    up = nodes.find((n) => n.id === parent);
  }
  const at = order.indexOf(place);
  const before = at > 0 ? order[at - 1] : undefined;
  const after = at >= 0 ? order[at + 1] : undefined;
  return (
    <div className="project-side-bar">
      <button type="button" onClick={onBack}>
        {t("project.side.back", { name: akte })}
      </button>
      <span className="project-muted project-side-path">
        {[...trail, ...path.map((n) => `${n.number} ${n.title}`), node.number].join(" › ")}
      </span>
      <button
        type="button"
        aria-label={t("project.side.previous")}
        title={t("project.side.previous")}
        disabled={!before}
        onClick={() => before && onOpen(before)}
      >
        ↑
      </button>
      <button
        type="button"
        aria-label={t("project.side.next")}
        title={t("project.side.next")}
        disabled={!after}
        onClick={() => after && onOpen(after)}
      >
        ↓
      </button>
    </div>
  );
}
