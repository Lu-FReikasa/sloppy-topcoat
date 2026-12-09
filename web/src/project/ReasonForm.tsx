import { useState } from "react";
import { useTranslation } from "react-i18next";

interface Props {
  /** what the button does: close an Akte or reopen a closed one (D138, both say why) */
  mode: "close" | "reopen";
  onSubmit: (reason: string) => void;
  onCancel: () => void;
}

/** The reason line for closing or reopening an Akte; the reason goes into its Verlauf. */
export function ReasonForm({ mode, onSubmit, onCancel }: Props) {
  const { t } = useTranslation();
  const [reason, setReason] = useState("");
  return (
    <form
      className="project-form project-bar"
      onSubmit={(e) => {
        e.preventDefault();
        if (reason.trim()) onSubmit(reason.trim());
      }}
    >
      <input
        aria-label={t("project.reasonLabel")}
        placeholder={t("project.reasonLabel")}
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        maxLength={2000}
        autoFocus
      />
      <button type="submit" disabled={!reason.trim()}>
        {t(mode === "close" ? "project.closeDo" : "project.reopenDo")}
      </button>
      <button type="button" onClick={onCancel}>
        {t("project.cancel")}
      </button>
    </form>
  );
}
