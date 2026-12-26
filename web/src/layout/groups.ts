// The tool groups a workspace or a profile can name (hub/src/topcoat_hub/tool_groups.py and
// ui/access.py). `web` is not among them: the internet is its own switch.
import type { Translate } from "../i18n/translate";

/** The groups that have tools, in the hub's order. A group the hub has and this list does not is
 *  kept when a form saves, but nobody can tick it. */
export const TOOL_GROUPS: readonly string[] = [
  "docker",
  "journal",
  "host",
  "network",
  "monitors",
  "reach",
  "notes",
  "identity",
  "topcoat",
  "github",
  "shell",
  "workshop",
  "trace",
  "project",
  "wiki",
  "sheets",
  "infra",
  "screen",
];

export function groupLabel(t: Translate, key: string): string {
  return t(`scope.name.${key}`, { defaultValue: key });
}
