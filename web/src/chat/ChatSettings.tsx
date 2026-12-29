import { ChatListSwitch } from "./ChatListSwitch";
import { ClientSettings } from "../desktop/ClientSettings";
import {
  useCallback,
  useEffect,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import { useTranslation } from "react-i18next";
import { UnauthorizedError, type ApiClient } from "../api/client";
import { announceInstructionsChange, onInstructionsChange } from "../instructions/personaUi";
import { describeError, toActionError } from "../errors";
import type { ChatSettings as Settings, Quality } from "../types";

interface Props {
  api: ApiClient;
  /** One part only, for a section of Settings: the chat list (General), the answers (Assistant),
   *  the memory switch (Memory). Without it the whole page as before. */
  part?: "chatlist" | "assistant" | "memory";
}

type Personal = Settings["user"];

/** The hub stores the personal record as a whole; a section changes only the fields edited in it.
 *  The others go back as they are stored *now*: read again, so neither an unsaved edit of another
 *  section nor a value this page read long ago is written over them. */
async function savePersonal(api: ApiClient, changes: Partial<Personal>): Promise<Settings> {
  const stored = (await api.chatSettings()).user;
  // persona_id is read-only here (the personas page changes it): the hub refuses it in this body
  const { persona_id: _persona, ...rest } = { ...stored, ...changes };
  return api.putChatSettings(rest);
}

interface SectionProps {
  title: string;
  scope: "personal" | "hub";
  hint?: ReactNode;
  dirty: boolean;
  valid?: boolean;
  justSaved: boolean;
  error: string | null;
  onSave: () => void;
  children: ReactNode;
  testId: string;
  /** The `data-setting` anchor of the block (Settings jumps there). */
  anchor?: string;
}

/** One block of the settings page: its own heading and scope, its own Save button directly
 *  below the fields, and its own "unsaved changes" / "saved" state. */
function SettingsSection(p: SectionProps) {
  const { t } = useTranslation();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (p.dirty && p.valid !== false) p.onSave();
  };
  return (
    <form
      className="form settings-section card"
      onSubmit={submit}
      data-testid={p.testId}
      data-setting={p.anchor}
    >
      <header className="settings-section-head">
        <h2>{p.title}</h2>
        <span className={`scope-badge scope-${p.scope}`}>
          {p.scope === "personal"
            ? t("settings.scopePersonal")
            : t("settings.scopeHub")}
        </span>
      </header>
      {p.hint && <p className="muted small">{p.hint}</p>}
      {p.error && (
        <p className="error" role="alert">
          {p.error}
        </p>
      )}
      {p.children}
      <div className="settings-save">
        <button
          type="submit"
          className="primary"
          disabled={!p.dirty || p.valid === false}
        >
          {t("settings.save")}
        </button>
        {p.dirty ? (
          <span className="unsaved small" role="status">
            {t("settings.unsaved")}
          </span>
        ) : p.justSaved ? (
          <span className="saved small" role="status">
            {t("settings.saved")}
          </span>
        ) : null}
      </div>
    </form>
  );
}

/** The person's own settings (Settings › Me, docs/DESKTOP.md): the chat (model, form of address,
 *  system prompt, temperature, quality, internet), the memory switch and the external model, each
 *  section with its own Save. The hub's models are the admin's, in Administration › System. */
export function ChatSettings({ api, part }: Props) {
  const { t, i18n } = useTranslation();
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState<string | null>(null);

  const fail = useCallback(
    (err: unknown) => {
      if (!(err instanceof UnauthorizedError))
        setError(describeError(toActionError(err), t, i18n));
    },
    [t, i18n],
  );

  useEffect(() => {
    const read = () => void api.chatSettings().then(setSettings, fail);
    read();
    // the persona "Your own text" is the system prompt, and the questionnaire sets the address
    return onInstructionsChange(read);
  }, [api, fail]);

  if (part === "chatlist") return <ChatListCard />;
  if (!settings) {
    return error ? (
      <p className="error" role="alert">
        {error}
      </p>
    ) : (
      <p className="muted">{t("app.loading")}</p>
    );
  }

  if (part === "assistant") return <ChatSection api={api} settings={settings} onSaved={setSettings} />;
  if (part === "memory") return <MemorySection api={api} settings={settings} onSaved={setSettings} />;
  return (
    <section>
      <h1>{t("settings.heading")}</h1>
      <ClientSettings api={api} />
      <ChatListCard />
      <ChatSection api={api} settings={settings} onSaved={setSettings} />
      <MemorySection api={api} settings={settings} onSaved={setSettings} />
    </section>
  );
}

function ChatListCard() {
  const { t } = useTranslation();
  return (
    <section className="card" data-setting="chatlist">
      <h2>{t("chatlist.heading")}</h2>
      <p className="muted small">{t("chatlist.hint")}</p>
      <ChatListSwitch />
    </section>
  );
}

interface SectionState {
  api: ApiClient;
  settings: Settings;
  onSaved: (s: Settings) => void;
}

function useSave(onSaved: (s: Settings) => void) {
  const { t, i18n } = useTranslation();
  const [error, setError] = useState<string | null>(null);
  const [justSaved, setJustSaved] = useState(false);
  const run = async (fn: () => Promise<Settings>) => {
    setError(null);
    try {
      onSaved(await fn());
      setJustSaved(true);
    } catch (err) {
      if (!(err instanceof UnauthorizedError))
        setError(describeError(toActionError(err), t, i18n));
    }
  };
  return { error, justSaved, run, edited: () => setJustSaved(false) };
}

interface ChatDraft {
  address?: "du" | "sie";
  quality?: Quality;
  internet?: boolean;
  prompt?: string;
  temperature?: string;
}

/** The fields of a draft that differ from `from`; the others follow what is stored again. */
function editedOnly(draft: ChatDraft, from: ChatDraft): ChatDraft {
  return Object.fromEntries(
    Object.entries(draft).filter(([field, value]) => value !== from[field as keyof ChatDraft]),
  );
}

function ChatSection({ api, settings, onSaved }: SectionState) {
  const { t } = useTranslation();
  const saved = settings.user;
  // only what was edited here: the other fields follow what is stored, also when it changes elsewhere
  const [draft, setDraft] = useState<ChatDraft>({});
  const stored: Required<ChatDraft> = {
    address: saved.address,
    quality: saved.quality ?? "balanced",
    internet: saved.internet ?? true,
    prompt: saved.system_prompt ?? "",
    temperature: saved.temperature === null ? "" : String(saved.temperature),
  };
  const { address, quality, internet, prompt, temperature } = { ...stored, ...draft };
  const { error, justSaved, run, edited } = useSave(onSaved);

  const temperatureValue =
    temperature.trim() === "" ? null : Number(temperature.replace(",", "."));
  const valid =
    temperatureValue === null ||
    (Number.isFinite(temperatureValue) &&
      temperatureValue >= 0 &&
      temperatureValue <= 2);
  const promptValue = prompt.trim() || null;
  const changes: Partial<Personal> = {
    ...(address !== saved.address ? { address } : {}),
    ...(quality !== (saved.quality ?? "balanced") ? { quality } : {}),
    ...(internet !== (saved.internet ?? true) ? { internet } : {}),
    ...(promptValue !== saved.system_prompt ? { system_prompt: promptValue } : {}),
    ...(temperatureValue !== saved.temperature ? { temperature: temperatureValue } : {}),
  };
  const change = (edit: ChatDraft) => {
    edited();
    setDraft((d) => editedOnly({ ...d, ...edit }, stored)); // set back by hand: not edited
  };
  const save = async () => {
    const now = await savePersonal(api, changes);
    setDraft((d) => editedOnly(d, draft)); // only what was typed meanwhile stays
    announceInstructionsChange(); // the persona "Your own text" follows the system prompt
    return now;
  };

  return (
    <SettingsSection
      testId="settings-chat"
      title={t("settings.chatSection")}
      scope="personal"
      hint={t("settings.chatHint")}
      dirty={Object.keys(changes).length > 0}
      valid={valid}
      justSaved={justSaved}
      error={error}
      onSave={() => void run(save)}
    >
      <label data-setting="assistant-address">
        <span>{t("settings.address")}</span>
        <select
          value={address}
          onChange={(e) => change({ address: e.target.value as "du" | "sie" })}
        >
          <option value="du">{t("settings.addressDu")}</option>
          <option value="sie">{t("settings.addressSie")}</option>
        </select>
      </label>
      <p className="muted small">{t("settings.addressHint")}</p>
      <label data-setting="assistant-quality">
        <span>{t("quality.defaultLabel")}</span>
        <select
          value={quality}
          onChange={(e) => change({ quality: e.target.value as Quality })}
        >
          {(["fast", "balanced", "thorough"] as const).map((q) => (
            <option key={q} value={q}>
              {t(`quality.${q}`)}
            </option>
          ))}
        </select>
      </label>
      <p className="muted small">{t("quality.defaultHint")}</p>
      <label className="check" data-setting="assistant-internet">
        <input
          type="checkbox"
          checked={internet}
          onChange={(e) => change({ internet: e.target.checked })}
        />
        <span>{t("internet.defaultLabel")}</span>
      </label>
      <p className="muted small">{t("internet.defaultHint")}</p>
      {/* rarely needed: closed unless something is set there (decided 2026-11-12) */}
      <details className="settings-advanced" data-setting="assistant-advanced" open={Boolean(saved.system_prompt) || typeof saved.temperature === "number" || !valid}>
        <summary>{t("settings.advanced")}</summary>
        <p className="muted small">{t("settings.advancedHint")}</p>
        <label>
          <span>{t("settings.systemPrompt")}</span>
          <textarea
            rows={6}
            maxLength={4000}
            value={prompt}
            onChange={(e) => change({ prompt: e.target.value })}
          />
        </label>
        <p className="muted small">{t("settings.systemPromptHint")}</p>
        <label>
          <span>{t("settings.temperature")}</span>
          <input
            inputMode="decimal"
            value={temperature}
            placeholder={t("settings.temperatureDefault")}
            aria-invalid={!valid}
            onChange={(e) => change({ temperature: e.target.value })}
          />
        </label>
        {!valid && (
          <p className="error small" role="alert">
            {t("settings.temperatureInvalid")}
          </p>
        )}
      </details>
    </SettingsSection>
  );
}

function MemorySection({ api, settings, onSaved }: SectionState) {
  const { t } = useTranslation();
  const saved = settings.user;
  const [draft, setDraft] = useState<boolean | null>(null); // null = as it is stored
  const enabled = draft ?? saved.memory_enabled;
  const { error, justSaved, run, edited } = useSave(onSaved);
  return (
    <SettingsSection
      testId="settings-memory"
      anchor="memory-switch"
      title={t("settingsApp.item.memory-switch")}
      scope="personal"
      hint={t("settings.memoryHint")}
      dirty={enabled !== saved.memory_enabled}
      justSaved={justSaved}
      error={error}
      onSave={() =>
        void run(async () => {
          const now = await savePersonal(api, { memory_enabled: enabled });
          setDraft((d) => (d === enabled ? null : d));
          return now;
        })
      }
    >
      <label className="check">
        <input
          type="checkbox"
          checked={enabled}
          onChange={(e) => {
            edited();
            setDraft(e.target.checked === saved.memory_enabled ? null : e.target.checked);
          }}
        />
        <span>{t("settings.memory")}</span>
      </label>
    </SettingsSection>
  );
}
