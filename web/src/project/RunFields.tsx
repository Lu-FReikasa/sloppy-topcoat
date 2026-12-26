import { useTranslation } from "react-i18next";
import type { TaskRun } from "./types";

/** How a task is run (X2), as the form edits it: every value a text, as typed. */
export interface RunDraft {
  application: string;
  write: boolean;
  result: string;
  program: string;
  models: string;
  area: string;
  files: string;
  page: string;
}

const APPLICATIONS = ["research", "dev", "project", "admin"] as const;
// only these applications may propose changes (the hub refuses "write" elsewhere in a plan)
const WRITING: ReadonlySet<string> = new Set(["dev", "admin"]);
const COLUMN_SEPARATOR = "|";
const LIST_SEPARATOR = ",";

const list = (text: string, separator: string): string[] =>
  text
    .split(separator)
    .map((part) => part.trim())
    .filter((part) => part !== "");

/** The form's texts for a task's run. */
export function toDraft(run: TaskRun | null | undefined): RunDraft {
  const models = Object.entries(run?.models ?? {}).map(
    ([role, model]) => `${role}=${model}`,
  );
  return {
    application: run?.application ?? "",
    write: run?.mode === "write",
    result: (run?.result ?? []).join(` ${COLUMN_SEPARATOR} `),
    program: run?.program ?? "",
    models: models.join(`${LIST_SEPARATOR} `),
    area: run?.area ?? "",
    files: (run?.files ?? []).join(`${LIST_SEPARATOR} `),
    page: run?.page ?? "",
  };
}

/** The run object the form sends (only the keys that are set; null when none is). The hub
 *  checks every value and names the key it refuses. */
export function fromDraft(draft: RunDraft): TaskRun | null {
  const run: TaskRun = {};
  if (draft.application)
    run.application = draft.application as TaskRun["application"];
  if (draft.write && WRITING.has(draft.application)) run.mode = "write";
  const result = list(draft.result, COLUMN_SEPARATOR);
  if (result.length > 0) run.result = result;
  if (draft.program.trim()) run.program = draft.program.trim();
  // every typed entry is sent, also one the hub will refuse ("judge: small"): dropping it here
  // would lose it without a word, while the hub names the key it does not take
  const pairs = list(draft.models, LIST_SEPARATOR).map((pair) => {
    const at = pair.indexOf("=");
    return at < 0
      ? [pair, ""]
      : [pair.slice(0, at).trim(), pair.slice(at + 1).trim()];
  });
  if (pairs.length > 0) run.models = Object.fromEntries(pairs);
  if (draft.area.trim()) run.area = draft.area.trim();
  const files = list(draft.files, LIST_SEPARATOR);
  if (files.length > 0) run.files = files;
  if (draft.page.trim()) run.page = draft.page.trim();
  return Object.keys(run).length > 0 ? run : null;
}

/** Whether the form changed the run (compared as the hub would store it). */
export function runChanged(
  draft: RunDraft,
  run: TaskRun | null | undefined,
): boolean {
  const before = fromDraft(toDraft(run));
  return JSON.stringify(fromDraft(draft)) !== JSON.stringify(before);
}

/** The "Run" part of a task's form: where it is done, whether it may propose changes, the
 *  columns of its result and the program; the model per role and a repository task's part, files
 *  and wiki page under "More". */
export function RunFields({
  draft,
  onChange,
}: {
  draft: RunDraft;
  onChange: (draft: RunDraft) => void;
}) {
  const { t } = useTranslation();
  const set = (key: keyof RunDraft, value: string | boolean) =>
    onChange({ ...draft, [key]: value });
  const text = (key: Exclude<keyof RunDraft, "write" | "application">) => (
    <label key={key}>
      {t(`project.run.${key}`)}
      <input
        value={draft[key]}
        onChange={(e) => set(key, e.target.value)}
        placeholder={t(`project.run.${key}Hint`)}
        maxLength={400}
      />
    </label>
  );
  const canWrite = WRITING.has(draft.application);
  return (
    <fieldset className="project-extra project-run" data-testid="run-fields">
      <legend>{t("project.run.legend")}</legend>
      <label>
        {t("project.run.application")}
        <select
          value={draft.application}
          onChange={(e) => set("application", e.target.value)}
        >
          <option value="">{t("project.run.none")}</option>
          {APPLICATIONS.map((app) => (
            <option key={app} value={app}>
              {t(`project.app.${app}`)}
            </option>
          ))}
        </select>
      </label>
      <label className="project-bar">
        <input
          type="checkbox"
          checked={draft.write && canWrite}
          disabled={!canWrite}
          onChange={(e) => set("write", e.target.checked)}
        />
        {t("project.run.write")}
      </label>
      {text("result")}
      {text("program")}
      <details>
        <summary>{t("project.run.more")}</summary>
        {text("models")}
        {text("area")}
        {text("files")}
        {text("page")}
      </details>
    </fieldset>
  );
}
