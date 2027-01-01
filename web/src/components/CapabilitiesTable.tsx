import { Fragment, useState } from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { capabilityDescription } from "../i18n/shipped";
import { oneLine } from "../summaries";
import { capabilityStatus } from "../tools";
import type { NodeCapabilities, NodeDetail } from "../types";

interface Props {
  api: ApiClient;
  node: NodeDetail;
  caps: NodeCapabilities;
  /** The switches were saved: load the node and the capabilities again. */
  onSaved: () => void;
}

/**
 * What the node offers, with a switch per capability and per group (config.capabilities). The
 * page is an admin's; the hub refuses anybody else's save. A capability that is switched on but
 * not offered right now keeps its place in the config.
 */
export function CapabilitiesTable({ api, node, caps, onSaved }: Props) {
  const { t, i18n } = useTranslation();
  const config = node.config ?? {};
  const stored = Array.isArray(config.capabilities) ? (config.capabilities as string[]) : [];
  const [draft, setDraft] = useState<ReadonlySet<string> | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const on = draft ?? new Set(stored);

  const groups = new Map<string, NodeCapabilities["offered"]>();
  for (const c of caps.offered) {
    const group = c.name.split(".")[0] ?? c.name;
    groups.set(group, [...(groups.get(group) ?? []), c]);
  }

  function toggle(names: string[], checked: boolean) {
    const next = new Set(on);
    for (const name of names) {
      if (checked) next.add(name);
      else next.delete(name);
    }
    const same = next.size === new Set(stored).size && stored.every((n) => next.has(n));
    setDraft(same ? null : next);
    setError(null);
  }

  async function save() {
    if (!draft) return;
    const capabilities = [
      ...stored.filter((n) => draft.has(n)),
      ...[...draft].filter((n) => !stored.includes(n)),
    ];
    setBusy(true);
    setError(null);
    try {
      await api.putNodeConfig(node.id, { ...config, capabilities });
      onSaved();
      setDraft(null);
    } catch (err) {
      if (err instanceof UnauthorizedError) return;
      setError(describeError(toActionError(err), t, i18n));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="table-wrap">
        <table className="models capabilities">
          <thead>
            <tr>
              <th>{t("tools.colOn")}</th>
              <th>{t("tools.colName")}</th>
              <th>{t("tools.colDescription")}</th>
              <th>{t("tools.colState")}</th>
            </tr>
          </thead>
          <tbody>
            {[...groups].map(([group, list]) => {
              const names = list.map((c) => c.name);
              const count = names.filter((n) => on.has(n)).length;
              return (
                <Fragment key={group}>
                  <tr className="capability-group">
                    <td>
                      <input
                        type="checkbox"
                        aria-label={t("tools.allOf", { group })}
                        checked={count === names.length}
                        ref={(el) => {
                          if (el) el.indeterminate = count > 0 && count < names.length;
                        }}
                        disabled={busy || node.config === null}
                        onChange={(e) => toggle(names, e.target.checked)}
                      />
                    </td>
                    <th colSpan={3} scope="colgroup">
                      {group}.* <span className="muted">({count}/{names.length})</span>
                    </th>
                  </tr>
                  {list.map((c) => (
                    <tr key={c.name}>
                      <td>
                        <input
                          type="checkbox"
                          aria-label={t("tools.switch", { capability: c.name })}
                          checked={on.has(c.name)}
                          disabled={busy || node.config === null}
                          onChange={(e) => toggle([c.name], e.target.checked)}
                        />
                      </td>
                      <td className="model-name">{c.name}</td>
                      <td className="capability-description">
                        <OneLine text={capabilityDescription(c, t)} />
                        {!c.read_only && (
                          <span className="kind-badge">{t("tools.changes")}</span>
                        )}
                      </td>
                      <td className="capability-state">
                        {t(`tools.status.${capabilityStatus(c, caps.enabled, caps.usable)}`)}
                      </td>
                    </tr>
                  ))}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {draft && (
        <div className="dialog-actions">
          <button type="button" onClick={() => setDraft(null)} disabled={busy}>
            {t("dialog.cancel")}
          </button>
          <button type="button" className="primary" onClick={() => void save()} disabled={busy}>
            {t("tools.saveSwitches")}
          </button>
        </div>
      )}
    </>
  );
}

/** A description in one line; when that leaves something out, the line opens the whole text. */
function OneLine({ text }: { text: string }) {
  const { line, folded } = oneLine(text);
  if (!folded) return <>{text}</>;
  return (
    <details className="one-line">
      <summary>{line}</summary>
      <p>{text}</p>
    </details>
  );
}
