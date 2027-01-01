import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { scanRootProblem, scanRootsOf, withScanRoots } from "./scan";

/**
 * Which folders or drives of a machine the disk usage view may look into. The person decides:
 * nothing is looked at before they add it, and saving is what switches the scan on for the node.
 */
export function ScanRoots({
  api,
  nodeId,
  onSaved,
}: {
  api: ApiClient;
  nodeId: string;
  onSaved: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [config, setConfig] = useState<Record<string, unknown> | null>(null);
  const [draft, setDraft] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const fail = (err: unknown) => {
    if (!(err instanceof UnauthorizedError)) setProblem(describeError(toActionError(err), t, i18n));
  };

  useEffect(() => {
    let live = true;
    api.getNode(nodeId).then(
      (n) => live && setConfig(n.config),
      (err: unknown) => live && setProblem(describeError(toActionError(err), t, i18n)),
    );
    return () => {
      live = false;
    };
  }, [api, nodeId, t, i18n]);

  async function save(roots: string[]) {
    if (!config) return;
    setBusy(true);
    setProblem(null);
    try {
      // the stored config is read again, so a change made meanwhile is not written over
      const fresh = (await api.getNode(nodeId)).config ?? config;
      const next = withScanRoots(fresh, roots);
      await api.putNodeConfig(nodeId, next);
      setConfig(next);
      setDraft("");
      onSaved();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  const roots = scanRootsOf(config);
  function add() {
    const path = draft.trim();
    const p = scanRootProblem(path);
    if (p !== null) setProblem(t(`storage.problem.${p}`));
    else if (!roots.includes(path)) void save([...roots, path]);
  }

  return (
    <div className="storage-roots">
      <p className="muted small">{t("storage.rootsIntro")}</p>
      <ul>
        {roots.map((r) => (
          <li key={r}>
            <code>{r}</code>{" "}
            <button
              type="button"
              disabled={busy}
              aria-label={t("storage.removeRoot", { path: r })}
              onClick={() => void save(roots.filter((x) => x !== r))}
            >
              {t("storage.remove")}
            </button>
          </li>
        ))}
      </ul>
      <label>
        {t("storage.addLabel")}{" "}
        <input
          type="text"
          value={draft}
          spellCheck={false}
          disabled={busy || !config}
          onChange={(e) => {
            setDraft(e.target.value);
            setProblem(null);
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") add();
          }}
        />
      </label>{" "}
      <button type="button" disabled={busy || !config || draft.trim() === ""} onClick={add}>
        {t("storage.add")}
      </button>
      {problem && (
        <p className="error" role="alert">
          {problem}
        </p>
      )}
    </div>
  );
}
