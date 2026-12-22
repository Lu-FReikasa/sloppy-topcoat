import type { Translate } from "../i18n/translate";
import type { ReportLine } from "./types";

function str(value: unknown): string {
  return value === undefined || value === null ? "" : String(value);
}

/** One finding of a machine's digest as a line in the person's language: the machine, then what was
 *  found. A finding from before its parts were kept (#695) has the hub's English text only. */
export function lineOf(topic: string, f: ReportLine, t: Translate): string {
  const p = f.params;
  const event = str(p.event);
  const text =
    Object.keys(p).length === 0
      ? f.text
      : t(`inbox.lab.line.${topic}`, {
          defaultValue: f.text,
          label: str(p.label),
          count: str(p.count),
          usual: str(p.usual),
          component: str(p.component),
          event: event ? t(`inbox.lab.event.${event}`, { defaultValue: event }) : "",
          problem: str(p.problem),
          monitor: str(p.monitor),
        });
  return f.node ? `${f.node}: ${text}` : text;
}
