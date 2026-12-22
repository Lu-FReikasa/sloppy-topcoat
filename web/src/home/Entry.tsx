import type { ReactNode } from "react";

/** One line of the Overview: a sign, a title that says what it is, and what stands at its end. With
 *  `open` set it unfolds its card (`children`) below the line. */
export function Entry({
  title,
  meta,
  mark,
  open,
  panel,
  hint,
  kind,
  onClick,
  action,
  children,
}: {
  title: string;
  meta: ReactNode;
  mark?: ReactNode;
  open?: boolean;
  /** The id of the unfolded card. */
  panel?: string;
  hint?: string;
  kind?: string;
  /** Without it the line is plain text. */
  onClick?: () => void;
  /** A button at the end of the line, beside what the line itself opens. */
  action?: ReactNode;
  children?: ReactNode;
}) {
  const line = (
    <>
      <span className="home-mark" aria-hidden="true">
        {mark ?? (open ? "▾" : "▸")}
      </span>
      <span className="home-title">{title}</span>
      <span className="home-meta">{meta}</span>
    </>
  );
  return (
    <li className={`home-entry${open ? " is-open" : ""}`} data-kind={kind}>
      <div className="home-row">
        {onClick ? (
          <button
            type="button"
            className="home-line"
            aria-expanded={open}
            aria-controls={open ? panel : undefined}
            title={hint}
            onClick={onClick}
          >
            {line}
          </button>
        ) : (
          <div className="home-line">{line}</div>
        )}
        {action}
      </div>
      {open && (
        <div id={panel} className="home-card">
          {children}
        </div>
      )}
    </li>
  );
}
