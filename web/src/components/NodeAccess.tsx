import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, type ApiClient } from "../api/client";
import type { NodeAccess as Access } from "../types";
import { askConfirm } from "./askConfirm";

/** Whose node this is and who else may use its models (D156). Another person's node is shown, not
 *  changed: only its owner does that. */
export function NodeAccess({ api, nodeId }: { api: ApiClient; nodeId: string }) {
  const { t } = useTranslation();
  const [access, setAccess] = useState<Access | null>(null);
  const [shared, setShared] = useState<string[]>([]);
  const [owner, setOwner] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  function show(a: Access) {
    setAccess(a);
    setShared(a.users.filter((u) => u.shared).map((u) => u.id));
    setOwner("");
  }

  useEffect(() => {
    let cancelled = false;
    api.nodeAccess(nodeId).then(
      (a) => {
        if (!cancelled) show(a);
      },
      (err: unknown) => {
        if (!cancelled) setMessage({ ok: false, text: errorText(err) });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [api, nodeId]);

  async function save() {
    const next = access?.users.find((u) => u.id === owner);
    if (next && !(await askConfirm(t("nodeAccess.confirmOwner", { name: next.name })))) return;
    setBusy(true);
    setMessage(null);
    try {
      show(await api.setNodeAccess(nodeId, { shared, ...(owner ? { owner_id: owner } : {}) }));
      setMessage({ ok: true, text: t("nodeAccess.saved") });
    } catch (err) {
      setMessage({ ok: false, text: errorText(err) });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section data-testid="node-access">
      <h2>{t("nodeAccess.heading")}</h2>
      {access && (
        <>
          <p>
            {t("nodeAccess.owner", { name: access.owner_name ?? t("nodeAccess.house") })}
          </p>
          {!access.can_change && <p className="muted small">{t("nodeAccess.foreign")}</p>}
          {access.can_change && access.users.length > 0 && (
            <>
              <fieldset>
                <legend>{t("nodeAccess.shared")}</legend>
                {access.users.map((u) => (
                  <label key={u.id}>
                    <input
                      type="checkbox"
                      checked={shared.includes(u.id)}
                      onChange={(e) =>
                        setShared(
                          e.target.checked
                            ? [...shared, u.id]
                            : shared.filter((id) => id !== u.id),
                        )
                      }
                    />
                    {u.name}
                  </label>
                ))}
              </fieldset>
              <label>
                {t("nodeAccess.handOver")}
                <select value={owner} onChange={(e) => setOwner(e.target.value)}>
                  <option value="">{t("nodeAccess.keep")}</option>
                  {access.users.map((u) => (
                    <option key={u.id} value={u.id}>
                      {u.name}
                    </option>
                  ))}
                </select>
              </label>
              <div className="power-actions">
                <button type="button" onClick={() => void save()} disabled={busy}>
                  {t("nodeAccess.save")}
                </button>
              </div>
            </>
          )}
        </>
      )}
      {message && (
        <p className={message.ok ? "muted" : "error"} role={message.ok ? "status" : "alert"}>
          {message.text}
        </p>
      )}
    </section>
  );
}

function errorText(err: unknown): string {
  return err instanceof ApiError ? err.message : String(err);
}
