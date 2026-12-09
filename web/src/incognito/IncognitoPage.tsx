import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type FormEvent,
} from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { Markdown } from "../chat/Markdown";
import { ImageAttachButton, ImageDraftStrip, MessageImages } from "../chat/ChatImages";
import { imageFiles, pastedImages, useImageDraft } from "../chat/images";
import { requestOpen } from "../layout/intent";
import type { IncognitoMessage, IncognitoTab } from "../types";
import { reducedMotion } from "../motion";
import { Burning } from "./Burning";
import { MIN_LINES, useGrowingTextarea } from "../talk/growTextarea";
import { useTabList } from "../components/useTabList";
import { PushToTalkButton, VoiceProblemLine } from "../voice/PushToTalkButton";
import { usePushToTalk } from "../voice/usePushToTalk";

interface Props {
  api: ApiClient;
}

/** The incognito folder (docs/PLATFORM.md, section 3.9): conversations that are never written.
 *  They live in the memory of the hub only, know nothing of the person but what is said in the
 *  tab, may use the web (switchable per tab) and stay until they are burnt or the hub restarts. */
export function IncognitoPage({ api }: Props) {
  const tabList = useTabList();
  const { t, i18n } = useTranslation();
  const [tabs, setTabs] = useState<IncognitoTab[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
  const [messages, setMessages] = useState<IncognitoMessage[]>([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [burning, setBurning] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  // counts the questions sent on this page: a tab's messages that were read before the latest
  // question went out are older than what the page shows, so they must not replace it (#346)
  const sent = useRef(0);
  const box = useRef<HTMLTextAreaElement>(null);
  const room = useRef<HTMLElement>(null);
  useGrowingTextarea(box, draft);
  // D125: images of the next question; the hub keeps them in the tab, in memory only
  const pictures = useImageDraft();
  const loadImage = useCallback(
    (imageId: string) => api.incognitoImage(current ?? "", imageId),
    [api, current],
  );

  function choose(id: string | null) {
    setMessages([]);
    setCurrent(id);
  }

  const tab = tabs.find((x) => x.id === current) ?? null;

  const reload = useCallback(() => {
    api.incognitoTabs().then(
      (r) => {
        setTabs(r.tabs);
        setError(null);
      },
      () => setError(t("incognito.loadFailed")),
    );
  }, [api, t]);
  useEffect(reload, [reload]);

  useEffect(() => {
    if (!current) return;
    let alive = true;
    const before = sent.current;
    const fresh = () => alive && sent.current === before;
    api.incognitoTab(current).then(
      (x) => fresh() && setMessages(x.messages ?? []),
      () => fresh() && setMessages([]),
    );
    return () => {
      alive = false;
    };
  }, [api, current]);

  // a block body: newer browsers return a Promise from scrollIntoView, and an effect must return
  // nothing or a cleanup function (React calls whatever comes back when the effect re-runs)
  useEffect(() => {
    bottom.current?.scrollIntoView?.({ block: "end" });
  }, [messages, busy]);

  async function create() {
    try {
      const x = await api.createIncognitoTab(true);
      reload();
      choose(x.id);
    } catch {
      setError(t("incognito.createFailed"));
    }
  }

  // push to talk (#600): what was said goes out as an incognito message, like typed text; the hub
  // takes the recording with `incognito: true` (no audit row) and the answer is read out
  const latest = useRef<(text: string) => void>(() => undefined);
  const voice = usePushToTalk(
    api,
    { incognito: true, language: (i18n.language || "auto").slice(0, 2) },
    (text) => latest.current(text),
  );
  // the tab the key went down in: what was said belongs there, not in a tab chosen meanwhile
  const saidIn = useRef<string | null>(null);
  const talkKey = {
    ...voice,
    press: () => {
      saidIn.current = current;
      voice.press();
    },
  };
  /** what was said, kept in the box after what is typed there */
  const keep = (text: string) => setDraft((d) => (d.trim() ? `${d.trim()} ${text}` : text));

  async function send(e: FormEvent) {
    e.preventDefault();
    await ask(draft.trim(), pictures.images, false);
  }

  async function ask(content: string, images: typeof pictures.images, spoken: boolean) {
    if ((!content && images.length === 0) || !current || busy) return;
    if (!spoken) {
      setDraft("");
      pictures.clear();
    }
    setBusy(true);
    setError(null);
    sent.current += 1;
    const shown = images.map((i) => ({ id: i.key, width: 0, height: 0, src: i.preview }));
    setMessages((m) => [
      ...m,
      { role: "user", content, ...(shown.length ? { images: shown } : {}) },
    ]);
    try {
      const r = await api.sendIncognito(current, content, images.map((i) => i.data));
      setMessages((m) => [...m, r.message]);
      if (spoken) voice.answer(r.message.content, true);
      reload();
    } catch {
      if (spoken) voice.cancel();
      setError(t("incognito.answerFailed"));
      setMessages((m) => m.slice(0, -1));
      if (spoken) keep(content);
      else {
        setDraft(content);
        pictures.setImages(images);
      }
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    latest.current = (text: string) => {
      // an answer is still being written, or another tab is open now (the one it was said in may
      // be burnt): what was said waits in the box instead of being lost or sent to the wrong tab
      if (busy || !current || current !== saidIn.current) {
        keep(text);
        voice.cancel();
        return;
      }
      void ask(text, [], true);
    };
  });

  async function burn(id: string) {
    const finish = async () => {
      try {
        await api.deleteIncognitoTab(id);
      } catch {
        /* it may be gone already (a restart): the list is read again below */
      }
      setBurning(null);
      if (current === id) choose(null);
      reload();
    };
    if (reducedMotion()) return finish();
    setBurning(id);
    window.setTimeout(() => void finish(), 1400);
  }

  async function toggleInternet() {
    if (!tab) return;
    try {
      await api.updateIncognitoTab(tab.id, !tab.internet);
      reload();
    } catch {
      setError(t("incognito.updateFailed"));
    }
  }

  return (
    <section ref={room} className="incognito" aria-labelledby="incognito-heading">
      {/* the page's heading for screen readers' heading navigation; the design shows none (#621) */}
      <h1 id="incognito-heading" className="sr-only">
        {t("incognito.title")}
      </h1>
      <p className="muted small" data-testid="incognito-notice">
        {t("incognito.notice")}
      </p>
      <div className="incognito-bar">
        <button type="button" className="primary" onClick={() => void create()}>
          {t("incognito.new")}
        </button>
        <div className="incognito-tabs" role="tablist" {...tabList} aria-label={t("incognito.title")}>
          {tabs.map((x) => (
            <button
              key={x.id}
              type="button"
              role="tab"
              aria-selected={x.id === current}
              className={x.id === current ? "primary" : undefined}
              onClick={() => choose(x.id)}
            >
              {x.title || t("incognito.untitled")}
            </button>
          ))}
        </div>
      </div>
      {error && (
        <p className="bad" role="alert">
          {error}
        </p>
      )}
      {!tab && tabs.length === 0 && (
        <p className="muted">{t("incognito.empty")}</p>
      )}
      {!tab && tabs.length > 0 && (
        <p className="muted">{t("incognito.pick")}</p>
      )}
      {tab && (
        <div className="incognito-tab" data-testid="incognito-tab">
          <div className="incognito-tools">
            <label className="check">
              <input
                type="checkbox"
                checked={tab.internet}
                onChange={() => void toggleInternet()}
              />{" "}
              {t("incognito.internet")}
            </label>
            <span className="spacer" />
            <button
              type="button"
              onClick={() =>
                requestOpen({
                  module: "page.handovers",
                  props: { incognito: tab.id },
                })
              }
              disabled={messages.length === 0}
            >
              {t("incognito.handover")}
            </button>
            <button
              type="button"
              className="danger"
              onClick={() => void burn(tab.id)}
              disabled={burning !== null}
            >
              {t("incognito.burn")}
            </button>
          </div>
          {burning === tab.id ? (
            <Burning text={messages.map((m) => m.content).join("\n")} />
          ) : (
            <div className="incognito-messages" role="log" aria-live="polite">
              {messages.map((m, i) => (
                <div
                  key={i}
                  className={`talk-msg ${m.role === "user" ? "talk-user" : "talk-assistant"}`}
                >
                  {m.role === "assistant" ? (
                    <Markdown text={m.content} />
                  ) : (
                    <>
                      {m.images && m.images.length > 0 && (
                        <MessageImages images={m.images} load={loadImage} />
                      )}
                      {m.content}
                    </>
                  )}
                  {m.vision && !m.vision.sees && (
                    <p className="talk-calm small" role="status">
                      {t("images.blind")}
                    </p>
                  )}
                </div>
              ))}
              {busy && (
                <p className="muted talk-thinking">{t("talk.thinking")}</p>
              )}
              <div ref={bottom} />
            </div>
          )}
          <VoiceProblemLine voice={voice} />
          <ImageDraftStrip
            images={pictures.images}
            problem={pictures.problem}
            onRemove={pictures.remove}
          />
          <form
            className="talk-composer"
            onSubmit={(e) => void send(e)}
            onDragOver={(e) => {
              if (Array.from(e.dataTransfer.types).includes("Files")) e.preventDefault();
            }}
            onDrop={(e) => {
              const files = imageFiles(e.dataTransfer);
              if (files.length === 0) return;
              e.preventDefault();
              void pictures.add(files);
            }}
          >
            <ImageAttachButton onFiles={(files) => void pictures.add(files)} />
            <textarea
              ref={box}
              rows={MIN_LINES}
              value={draft}
              aria-label={t("incognito.placeholder")}
              placeholder={t("incognito.placeholder")}
              onChange={(e) => setDraft(e.target.value)}
              onPaste={(e) => {
                const files = pastedImages(e.clipboardData);
                if (files.length === 0) return;
                e.preventDefault();
                void pictures.add(files);
              }}
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  void send(e as unknown as FormEvent);
                }
              }}
            />
            <PushToTalkButton voice={talkKey} scope={room} disabled={busy} />
            <button
              type="submit"
              className="primary"
              disabled={busy || (!draft.trim() && pictures.images.length === 0)}
            >
              {t("talk.send")}
            </button>
          </form>
        </div>
      )}
    </section>
  );
}
