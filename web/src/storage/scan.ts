// The disk usage view's data (D161): what `storage.scan` answers, and the node config that says
// which folders it may look into. Pure, so the rules are tested without a page.

export const STORAGE_CAPABILITY = "storage.scan";

export interface Entry {
  name: string;
  kind: "dir" | "file" | "link";
  size: number;
  files?: number;
  newest?: string;
}

export interface Scan {
  path: string;
  size: number;
  files: number;
  scannedAt: string;
  entries: Entry[];
  moreEntries: number;
  moreSize: number;
  largest: Entry[];
  unreadable: number;
  otherFileSystems: number;
}

const num = (v: unknown): number => (typeof v === "number" ? v : 0);

function entries(v: unknown): Entry[] {
  return Array.isArray(v)
    ? v.filter(
        (e): e is Entry =>
          typeof e === "object" && e !== null && typeof (e as Entry).name === "string",
      )
    : [];
}

export function asScan(out: Record<string, unknown>): Scan {
  return {
    path: String(out.path ?? ""),
    size: num(out.size),
    files: num(out.files),
    scannedAt: String(out.scanned_at ?? ""),
    entries: entries(out.entries),
    moreEntries: num(out.more_entries),
    moreSize: num(out.more_size),
    largest: entries(out.largest),
    unreadable: num(out.unreadable_folders),
    otherFileSystems: num(out.other_file_systems),
  };
}

type Config = Record<string, unknown>;

function strings(v: unknown): string[] {
  return Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];
}

export function scanRootsOf(config: Config | null): string[] {
  const tools = config?.tools;
  return tools !== null && typeof tools === "object" ? strings((tools as Config).scan_roots) : [];
}

/** The config with these folders chosen: saving folders switches `storage.scan` on, none off. */
export function withScanRoots(config: Config, roots: string[]): Config {
  const tools: Config = { ...((config.tools as Config | undefined) ?? {}) };
  const caps = strings(config.capabilities).filter((c) => c !== STORAGE_CAPABILITY);
  if (roots.length === 0) {
    delete tools.scan_roots;
    return { ...config, tools, capabilities: caps };
  }
  tools.scan_roots = roots;
  const actions = strings(config.allowed_actions);
  return {
    ...config,
    tools,
    capabilities: [...caps, STORAGE_CAPABILITY],
    allowed_actions: actions.includes("capability.invoke")
      ? actions
      : [...actions, "capability.invoke"],
  };
}

export type ScanRootProblem = "empty" | "notAbsolute" | "unc" | "dots" | "stream" | "tooLong";

/** Why a folder cannot be chosen (the node refuses the same), or null. A whole drive is fine. */
export function scanRootProblem(raw: string): ScanRootProblem | null {
  const p = raw.trim();
  if (p === "") return "empty";
  if (p.length > 512) return "tooLong";
  if (/^[\\/]{2}/.test(p)) return "unc";
  const drive = /^[A-Za-z]:[\\/]/.test(p);
  if (!p.startsWith("/") && !drive) return "notAbsolute";
  const body = drive ? p.slice(2) : p;
  if (drive && body.includes(":")) return "stream";
  if (body.split(/[\\/]/).some((s) => s === "." || s === "..")) return "dots";
  return null;
}

export interface DuplicateGroup {
  size: number;
  files: { path: string; modified?: string }[];
  more: number;
}

export interface Duplicates {
  groups: DuplicateGroup[];
  redundant: number;
  moreGroups: number;
  unreadable: number;
  onlineOnly: number;
  capped: boolean;
  stopped: boolean;
}

export function asDuplicates(out: Record<string, unknown>): Duplicates {
  const groups = Array.isArray(out.groups) ? (out.groups as Record<string, unknown>[]) : [];
  return {
    groups: groups.map((g) => ({
      size: num(g.size),
      files: Array.isArray(g.files) ? (g.files as DuplicateGroup["files"]) : [],
      more: num(g.more_files),
    })),
    redundant: num(out.redundant_size),
    moreGroups: num(out.more_groups),
    unreadable: num(out.unreadable),
    onlineOnly: num(out.online_only),
    capped: out.capped === true,
    stopped: out.stopped === true,
  };
}
