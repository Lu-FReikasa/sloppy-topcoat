import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { MessageCard, MessageFacts, waitsForClick, type FactsLook } from "./MessageCards";
import type { ProjectMessageInfo, ProjectNode } from "./types";

/** The class names of a message's facts on the page. */
const ON_PAGE: FactsLook = {
  facts: "project-facts",
  note: "project-muted",
  ok: "project-ok",
  bad: "project-error",
  payload: "project-payload",
  text: undefined,
};

function MessagePanel({ info }: { info: ProjectMessageInfo }) {
  const { t } = useTranslation();
  return (
    <fieldset
      className="project-extra project-message"
      data-trust={info.trust ?? undefined}
    >
      <legend>{t("project.message")}</legend>
      <MessageFacts info={info} look={ON_PAGE} />
    </fieldset>
  );
}

/** The message of a node and the clicks it may wait for: a request or order that awaits the
 *  person, a proposal an application made on its own. Every click goes to the hub, which checks it
 *  again; nothing here decides anything. */
export function MessageBlock({
  api,
  node,
  onChanged,
  onError,
}: {
  api: ApiClient;
  node: ProjectNode;
  onChanged: () => void;
  onError: (err: unknown) => void;
}) {
  const { t } = useTranslation();
  const info = node.message;
  if (!info) return null;
  const run = (call: () => Promise<unknown>) =>
    void call().then(onChanged, onError);
  return (
    <>
      {/* a card that waits for a click shows the message itself */}
      {!waitsForClick(info) && <MessagePanel info={info} />}
      {info.task_id && (
        <p className="project-muted">
          {t("project.queued", { task: info.task_id.slice(0, 8) })}
        </p>
      )}
      <MessageCard api={api} node={node} info={info} run={run} />
    </>
  );
}
