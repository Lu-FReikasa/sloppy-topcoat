import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import type { DesktopUpdate } from "../types";
import { clientCommand, type ClientConfig, type ClientResult } from "./client";

/** Whether release `a` is newer than `b`, in the client's order (update.rs, `version_key`): a
 *  pre-release is older than its release. */
export function isNewer(a: string, b: string): boolean {
  const parts = (v: string) => {
    const [, core = "", pre = ""] = /^([^-]*)-?(.*)$/.exec(v) ?? [];
    return { core: core.split(".").map(Number), pre };
  };
  const [x, y] = [parts(a), parts(b)];
  for (const i of [0, 1, 2]) {
    const d = (x.core[i] ?? 0) - (y.core[i] ?? 0);
    if (d !== 0) return d > 0;
  }
  if (!x.pre || !y.pre) return !x.pre && !!y.pre;
  return x.pre > y.pre;
}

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

  // a refusal is kept here: `answer` is also the place of the answers about the keys and the look
  const [seen, setSeen] = useState(answer);
  if (answer !== seen) {
    setSeen(answer);
    if (answer?.what === "update" && !answer.ok) {
      setBusy(false);
      setProblem(answer.error ?? "?");
    }
  }

  // the client accepted the release: now it takes the download of the program
  useEffect(() => {
    if (answer?.what !== "update" || !answer.ok) return;
    api.desktopProgram().then(
      (url) => {
        const a = document.createElement("a");
        a.href = url;
        // no .exe: the browser part of the client may hold a downloaded program back
        a.download = "topcoat-desktop.update";
        a.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 60_000);
      },
      (e: unknown) => {
        setBusy(false);
        setProblem(String((e as Error).message ?? e));
      },
    );
  }, [answer, api]);

  const newer = offer?.version && isNewer(offer.version, config.version) ? offer.version : null;

  return (
    <div data-setting="client-update">
      <p>{t("client.update.version", { version: config.version })}</p>
      {!config.updates && <p className="muted small">{t("client.update.noKey")}</p>}
      {config.updates && offer && !newer && <p className="muted small">{t("client.update.current")}</p>}
      {config.updates && newer && (
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            setProblem(null);
            clientCommand("update", { manifest: offer!.manifest!, signature: offer!.signature! });
          }}
        >
          {t(busy ? "client.update.busy" : "client.update.button", { version: newer })}
        </button>
      )}
      {problem && (
        <p className="bad small" role="alert">
          {t("client.update.failed", { error: problem })}
        </p>
      )}
    </div>
  );
}
