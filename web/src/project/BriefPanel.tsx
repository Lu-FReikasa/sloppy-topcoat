// A brief for Claude (hub claude_brief.py, B1 of the local-first workflow, docs/WORKFLOW-LOCAL.md):
// the local model drafts it (program issue_brief), the person edits it here, the hub checks it
// (sections, no open question, every path:line in the live code), and "Copy" files it as an
// iteration of the issue and puts it on the clipboard. Nothing is sent anywhere: the person carries
// it to Claude.
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import type { BriefCheck, ProjectNode } from "./types";

export function BriefPanel({
  api,
  task,
  isAdmin,
  busy,
  act,
  onError,
}: {
  api: ApiClient;
  task: ProjectNode;
  /** the two drafts are runs of issue programs, which start only for an administrator */
  isAdmin: boolean;
  busy: boolean;
  act: (run: () => Promise<unknown>) => Promise<void>;
  onError: (err: unknown) => void;
}) {
  const { t } = useTranslation();
  const [text, setText] = useState<string | null>(null);
  const [check, setCheck] = useState<BriefCheck | null>(null);
  const [copied, setCopied] = useState(false);
  const running = task.status === "in_progress";

  const open = async () => {
    try {
      setText((await api.issueBrief(task.id)).text);
      setCheck(null);
      setCopied(false);
    } catch (err) {
      onError(err);
    }
  };

  const close = () => {
    setText(null);
    setCheck(null);
    setCopied(false);
  };

  const edit = (value: string) => {
    setText(value);
    setCheck(null); // a check holds for the text it was made of
    setCopied(false);
  };

  return (
    <div className="project-form" data-testid="issue-brief">
      <p>
        <strong>{t("issues.brief")}</strong>
      </p>
      <p className="small">{t("issues.briefHelp")}</p>
      {isAdmin && <p className="small">{t("issues.mockupHelp")}</p>}
      <div className="project-actions">
        {isAdmin && (
          <>
            <button
              type="button"
              disabled={busy || running}
              onClick={() => {
                close(); // the open text would be the old brief: "Open" reads the new draft once it is done
                void act(() => api.iterateProjectNode(task.id, { feedback: "", keep: false, program: "issue_brief" }));
              }}
            >
              {t("issues.briefDraft")}
            </button>
            <button
              type="button"
              disabled={busy || running}
              onClick={() => void act(() => api.iterateProjectNode(task.id, { feedback: "", keep: false, program: "issue_mockup" }))}
            >
              {t("issues.mockupDraft")}
            </button>
          </>
        )}
        <button type="button" disabled={busy} onClick={() => (text === null ? void open() : close())}>
          {text === null ? t("issues.briefOpen") : t("issues.briefClose")}
        </button>
      </div>
      {text !== null && (
        <>
          <label>
            {t("issues.brief")}
            <textarea rows={16} value={text} maxLength={20000} spellCheck={false} onChange={(e) => edit(e.target.value)} />
          </label>
          <div className="project-actions">
            <button
              type="button"
              disabled={busy}
              onClick={() => void act(async () => setCheck(await api.checkIssueBrief(task.id, text)))}
            >
              {t("issues.briefCheck")}
            </button>
            <button
              type="button"
              disabled={busy || !check?.ready}
              onClick={() =>
                void act(async () => {
                  await api.fileIssueBrief(task.id, text);
                  await navigator.clipboard.writeText(text);
                  setCopied(true);
                })
              }
            >
              {t("issues.briefCopy")}
            </button>
          </div>
          {copied && <p className="small" role="status">{t("issues.briefCopied")}</p>}
          {check && (
            <div className="small" role="status">
              <p>{check.ready ? t("issues.briefReady") : t("issues.briefNotReady")}</p>
              {check.problems.length > 0 && (
                <ul>
                  {check.problems.map((p, i) => (
                    <li key={i}>{p}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </>
      )}
    </div>
  );
}
