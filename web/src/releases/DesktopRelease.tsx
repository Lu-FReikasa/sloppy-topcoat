import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import type { Signing } from "./ReleasesPage";
import type { SigningKey } from "./sign";

/** The version a built client names itself (desktop/src-tauri/src/update.rs, `MARKER`). */
export function desktopVersionOf(program: ArrayBuffer): string | null {
  const text = new TextDecoder("latin1").decode(program);
  return /TOPCOAT-DESKTOP-VERSION:(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?);/.exec(text)?.[1] ?? null;
}

interface Picked {
  file: File;
  version: string;
  sha256: string;
}

/** Publish a desktop client: the admin picks the built program and the key file; the signature
 *  is made here and the key file stays on this machine. */
export function DesktopRelease({
  api,
  signing,
  knownKeys,
  onPublished,
}: {
  api: ApiClient;
  signing: Signing;
  knownKeys: string[];
  onPublished: () => void;
}) {
  const { t } = useTranslation();
  const [picked, setPicked] = useState<Picked | null>(null);
  const [key, setKey] = useState<SigningKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [supported, setSupported] = useState(true);
  // new file fields after each release: a field that still holds the key file does not tell when the
  // same file is picked again
  const [round, setRound] = useState(0);

  useEffect(() => {
    void signing.supported().then(setSupported);
  }, [signing]);

  const fail = (e: unknown) => setProblem(String((e as Error).message ?? e));

  const chooseProgram = async (file: File | undefined) => {
    setPicked(null);
    setProblem(null);
    setDone(null);
    if (!file) return;
    try {
      const bytes = await file.arrayBuffer();
      const version = desktopVersionOf(bytes);
      if (!version) return setProblem(t("releases.desktop.notAClient"));
      const sum = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
      const sha256 = Array.from(sum, (b) => b.toString(16).padStart(2, "0")).join("");
      setPicked({ file, version, sha256 });
    } catch (e) {
      fail(e);
    }
  };

  const chooseKey = async (file: File | undefined) => {
    setKey(null);
    setProblem(null);
    if (!file) return;
    try {
      const loaded = await signing.load(await file.text());
      if (!knownKeys.includes(loaded.keyId)) {
        return setProblem(t("releases.keyNotTrusted", { key: loaded.keyId, known: knownKeys.join(", ") }));
      }
      setKey(loaded);
    } catch (e) {
      fail(e);
    }
  };

  const publish = async () => {
    if (!picked || !key) return;
    setBusy(true);
    setProblem(null);
    try {
      const manifest = JSON.stringify({
        format: 1,
        product: "topcoat-desktop",
        channel: "desktop",
        version: picked.version,
        os: "windows",
        arch: "amd64",
        size: picked.file.size,
        sha256: picked.sha256,
        created: new Date().toISOString().replace(/\.\d+Z$/, "Z"),
      });
      await api.publishDesktop(picked.version, manifest, await signing.sign(key, manifest), picked.file);
      setDone(picked.version);
      setPicked(null);
      setKey(null);
      setRound((n) => n + 1);
      onPublished();
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="release-sign" aria-label={t("releases.desktop.title")}>
      <h2>{t("releases.desktop.title")}</h2>
      <p className="muted">{t("releases.desktop.hint")}</p>
      {!supported && (
        <p role="alert" className="error">
          {t("releases.noEd25519")}
        </p>
      )}
      <label>
        {t("releases.desktop.program")}
        <input key={`program-${round}`} type="file" accept=".exe" onChange={(e) => void chooseProgram(e.target.files?.[0])} />
      </label>
      {picked && (
        <p>
          {t("releases.desktop.found", { version: picked.version })} <code>{picked.sha256}</code>
        </p>
      )}
      <label>
        {t("releases.desktop.keyFile")}
        <input key={`key-${round}`} type="file" onChange={(e) => void chooseKey(e.target.files?.[0])} />
      </label>
      <button type="button" disabled={busy || !picked || !key} onClick={() => void publish()}>
        {t("releases.desktop.publish")}
      </button>
      {done && (
        <p role="status" className="project-ok">
          {t("releases.desktop.done", { version: done })}
        </p>
      )}
      {problem && (
        <p role="alert" className="error">
          {problem}
        </p>
      )}
    </section>
  );
}
