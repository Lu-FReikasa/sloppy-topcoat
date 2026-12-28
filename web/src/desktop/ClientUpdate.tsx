import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import type { DesktopUpdate } from "../types";
import { clientCommand, type ClientConfig, type ClientResult } from "./client";

/** The client's version and the button that replaces it with the newest release of the hub. The
 *  client checks the signature; this page only hands over what to expect, and then the program. */
export function ClientUpdate({
  api,
  config,
  answer,
}: {
  api: ApiClient;
  config: ClientConfig;
  answer: ClientResult | null;
}) {
  const { t } = useTranslation();
  const [offer, setOffer] = useState<DesktopUpdate | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    api.desktopUpdate().then(setOffer, (e: unknown) => setProblem(String((e as Error).message ?? e)));
  }, [api]);

  // the client accepted the release: now it takes the download of the program
  useEffect(() => {
    if (answer?.what !== "update" || !answer.ok) return;
    api.desktopProgram().then(
      (url) => {
        const a = document.createElement("a");
        a.href = url;
        a.download = "topcoat-desktop.exe";
        a.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
      },
      (e: unknown) => {
        setBusy(false);
        setProblem(String((e as Error).message ?? e));
      },
    );
  }, [answer, api]);

  const refused = answer?.what === "update" && !answer.ok ? answer.error : null;
  const error = problem ?? refused;
  const waiting = busy && !error;
  const newer =
    offer?.version && offer.version.localeCompare(config.version, undefined, { numeric: true }) > 0
      ? offer.version
      : null;

  return (
    <div data-setting="client-update">
      <p>{t("client.update.version", { version: config.version })}</p>
      {!config.updates && <p className="muted small">{t("client.update.noKey")}</p>}
      {config.updates && offer && !newer && <p className="muted small">{t("client.update.current")}</p>}
      {config.updates && newer && (
        <button
          type="button"
          disabled={waiting}
          onClick={() => {
            setBusy(true);
            setProblem(null);
            clientCommand("update", { manifest: offer!.manifest!, signature: offer!.signature! });
          }}
        >
          {t(waiting ? "client.update.busy" : "client.update.button", { version: newer })}
        </button>
      )}
      {error && (
        <p className="bad small" role="alert">
          {t("client.update.failed", { error })}
        </p>
      )}
    </div>
  );
}
