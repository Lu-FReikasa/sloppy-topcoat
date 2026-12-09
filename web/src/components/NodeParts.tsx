import { useTranslation } from "react-i18next";
import type { NodePart } from "../types";

/** The parts of a node's stack (D132 amendment, #845): containers of the same image that do one
 *  privileged job each. One row per part with its state; a part that does not answer turns the
 *  capabilities that need it off, so the box opens with a warning naming them. */
export function PartsSection({
  parts,
}: {
  parts: readonly NodePart[] | null | undefined;
}) {
  const { t } = useTranslation();
  if (!parts || parts.length === 0) return null;
  const broken = parts.filter((p) => p.state !== "ok");
  return (
    <section className="node-parts" data-testid="node-parts">
      <h2>{t("nodeParts.heading")}</h2>
      {broken.length > 0 && (
        <p className="warn-text" role="alert" data-testid="node-parts-warning">
          {t("nodeParts.warning", {
            names: broken.map((p) => p.name).join(", "),
          })}
        </p>
      )}
      <dl className="facts">
        {parts.map((p, i) => (
          // names are not unique by schema: the index keeps React's keys apart
          <PartRow key={`${p.name}-${i}`} part={p} />
        ))}
      </dl>
    </section>
  );
}

function PartRow({ part }: { part: NodePart }) {
  const { t } = useTranslation();
  const ok = part.state === "ok";
  return (
    <>
      <dt>
        {part.name}{" "}
        <span className="muted small">
          {t(`nodeParts.kind.${part.kind}`, { defaultValue: part.kind })}
        </span>
      </dt>
      <dd data-testid={`node-part-${part.name}`}>
        <span className={ok ? undefined : "warn-text"}>
          {t(`nodeParts.state.${part.state}`, { defaultValue: part.state })}
        </span>
        {part.version && (
          <span className="muted small">
            {" "}
            {t("nodeParts.version", { version: part.version })}
          </span>
        )}
        {!ok && (
          <span className="muted small">
            {" – "}
            {t(`nodeParts.needs.${part.kind}`, { defaultValue: "" })}
          </span>
        )}
        {part.detail && <span className="muted small"> ({part.detail})</span>}
      </dd>
    </>
  );
}
