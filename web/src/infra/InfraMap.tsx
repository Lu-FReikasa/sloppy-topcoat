import type { TFunction } from "i18next";
import { useCallback, useEffect, useMemo, useState, type CSSProperties } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { usePoll } from "../data/usePoll";
import { cabling, CARD_W, carrier, type Card } from "./layout";
import type { MachinesView } from "../types";
import type { InfraEntry, InfraLink, InfraMapView, InfraNetwork, InfraSource } from "./types";

const POLL_MS = 60_000;
const VIEWS = ["cabling", "hosts", "networks"] as const;
type View = (typeof VIEWS)[number];

function nameOf(e: InfraEntry, t: TFunction): string {
  return e.name || t("infra.unknownHost", { port: e.links[0]?.port ?? "?" });
}

function speed(mbit: number): string {
  return mbit >= 1000 ? `${mbit / 1000} Gbit/s` : `${mbit} Mbit/s`;
}

function linkText(l: InfraLink, t: TFunction): string {
  const parts = [
    l.wireless ? (l.ssid ?? t("infra.wifi")) : l.port ? t("infra.port", { port: l.port }) : "",
    l.speed_mbit ? speed(l.speed_mbit) : "",
  ];
  return parts.filter(Boolean).join(" · ");
}

/** The infrastructure map (D154): what hangs on which switch port, which virtual machine runs on
 *  which host and who is in which VLAN. Opening it reads the sources; while it is shown it reads
 *  them once a minute. What the map concluded itself and what could not be read is marked. */
export function InfraMap({ api, machines }: { api: ApiClient; machines?: MachinesView | null }) {
  const { t } = useTranslation();
  const [map, setMap] = useState<InfraMapView | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [view, setView] = useState<View>("cabling");
  const [vlan, setVlan] = useState<number | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [open, setOpen] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState(true); // opening it reads

  const read = useCallback(() => {
    api
      .refreshInfraMap()
      .then((m) => {
        setMap(m);
        setError(null);
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false));
  }, [api]);
  useEffect(() => {
    // the stored map at once, the fresh one when the sources have answered
    api.infraMap().then((m) => setMap((now) => now ?? m)).catch(() => undefined);
    read();
    // and again once the machines were arranged anew
  }, [api, read, machines]);
  usePoll(read, POLL_MS);

  const byId = useMemo(() => new Map((map?.entries ?? []).map((e) => [e.id, e])), [map]);
  const colour = useMemo(
    () => new Map((map?.networks ?? []).map((n, i) => [n.vlan, i < 8 ? i + 1 : 0])),
    [map],
  );
  const chosen = selected ? byId.get(selected) : undefined;
  const shared = { entries: map?.entries ?? [], vlan, colour, selected, onSelect: setSelected };

  return (
    <section className="infra" aria-label={t("infra.title")}>
      {error && (
        <p className="error" role="alert">
          {t("infra.loadError", { message: error })}
        </p>
      )}
      {!map && !error && <p className="muted">{t("app.loading")}</p>}
      {map && (
        <>
          <div className="infra-bar">
            <div role="group" aria-label={t("infra.view")} className="infra-switch">
              {VIEWS.map((v) => (
                <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)}>
                  {t(`infra.views.${v}`)}
                </button>
              ))}
            </div>
            <button type="button" disabled={busy}
              onClick={() => {
                setBusy(true);
                read();
              }}
            >
              {t("infra.refresh")}
            </button>
          </div>
          <Networks map={map} vlan={vlan} colour={colour} onPick={setVlan} />
          <Sources sources={map.sources} />
          {map.sources.length > 0 && map.entries.length === 0 && <p className="empty">{t("infra.empty")}</p>}
          {view === "cabling" && (
            <Cabling
              {...shared}
              open={open}
              onToggle={(id) =>
                setOpen((s) => {
                  const next = new Set(s);
                  if (!next.delete(id)) next.add(id);
                  return next;
                })
              }
            />
          )}
          {view === "hosts" && <Hosts {...shared} />}
          {view === "networks" && <ByNetwork {...shared} networks={map.networks} />}
          {chosen && (
            <Details e={chosen} byId={byId} map={map} colour={colour} onClose={() => setSelected(null)} />
          )}
          <Warnings map={map} onSelect={setSelected} />
        </>
      )}
    </section>
  );
}

type Colours = ReadonlyMap<number, number>;

interface Shared {
  entries: InfraEntry[];
  vlan: number | null;
  colour: Colours;
  selected: string | null;
  onSelect: (id: string) => void;
}

function VlanDot({ vlan, colour }: { vlan: number; colour: Colours }) {
  const slot = colour.get(vlan) ?? 0;
  return (
    <span className="infra-vlan">
      <i aria-hidden="true" style={{ "--dot": slot ? `var(--infra-vlan-${slot})` : "var(--off)" } as CSSProperties} />
      {vlan}
    </span>
  );
}

function VlanDots({ vlans, colour }: { vlans: number[]; colour: Colours }) {
  if (vlans.length === 0) return null;
  return (
    <span className="infra-vlans" title={`VLAN ${vlans.join(", ")}`}>
      {vlans.map((v) => (
        <VlanDot key={v} vlan={v} colour={colour} />
      ))}
    </span>
  );
}

/** The VLANs as the legend of the colours; a click highlights one everywhere. */
function Networks({
  map,
  vlan,
  colour,
  onPick,
}: {
  map: InfraMapView;
  vlan: number | null;
  colour: Colours;
  onPick: (v: number | null) => void;
}) {
  const { t } = useTranslation();
  if (map.networks.length === 0) return null;
  return (
    <div className="infra-legend" role="group" aria-label={t("infra.filter")}>
      {map.networks.map((n) => (
        <button
          key={n.vlan}
          type="button"
          aria-pressed={vlan === n.vlan}
          title={n.subnet ? t("infra.subnetHint") : undefined}
          onClick={() => onPick(vlan === n.vlan ? null : n.vlan)}
        >
          <VlanDot vlan={n.vlan} colour={colour} /> <strong>{n.name ?? "–"}</strong>{" "}
          {n.subnet && <span className="muted small">≈ {n.subnet}</span>}
        </button>
      ))}
    </div>
  );
}

/** What could not be read, or is old: the map never presents a stored read as the live state. */
function Sources({ sources }: { sources: InfraSource[] }) {
  const { t } = useTranslation();
  if (sources.length === 0) return <p className="notice">{t("infra.noSource")}</p>;
  const lines = sources.flatMap((s) => {
    const part = t(`infra.part.${s.part}`);
    const minutes = Math.round((s.age_seconds ?? 0) / 60);
    const out: string[] = [];
    if (s.state !== "ok" && s.state !== "never")
      out.push(t(`infra.source.${s.state}`, { part, node: s.node, capability: s.capability, reason: s.error ?? "" }));
    if (s.read_at && ["failed", "offline", "stale"].includes(s.state)) out.push(t("infra.lastKnown", { part, minutes }));
    if (s.truncated) out.push(t("infra.truncated", { part }));
    return [...out, ...s.notes.map((n) => t("infra.note", { note: n }))];
  });
  if (lines.length === 0) return null;
  return (
    <ul className="infra-sources notice">
      {lines.map((l) => (
        <li key={l}>{l}</li>
      ))}
    </ul>
  );
}

function Status({ e }: { e: InfraEntry }) {
  const { t } = useTranslation();
  const state = e.online === null ? "unknown" : e.online ? "online" : "offline";
  // shape and text besides the colour: a ring is offline
  return <span className={`infra-state is-${state}`} role="img" aria-label={t(`infra.state.${state}`)} title={t(`infra.state.${state}`)} />;
}

const inVlan = (e: InfraEntry, vlan: number | null) => vlan === null || e.vlans.includes(vlan);
const carries = (l: InfraLink | null, vlan: number) => l !== null && (l.native_vlan === vlan || l.tagged_vlans.includes(vlan));

/** One entry as a line in a card. */
function Row({ e, vlan, colour, selected, onSelect }: { e: InfraEntry } & Omit<Shared, "entries">) {
  const { t } = useTranslation();
  return (
    <button
      type="button"
      className={`infra-row${inVlan(e, vlan) ? "" : " is-dim"}`}
      aria-pressed={selected === e.id}
      onClick={() => onSelect(e.id)}
    >
      <Status e={e} />
      <span className="infra-name" title={nameOf(e, t)}>
        {nameOf(e, t)}
      </span>
      <VlanDots vlans={e.vlans} colour={colour} />
    </button>
  );
}

function Cabling({
  entries,
  open,
  onToggle,
  ...rest
}: Shared & { open: ReadonlySet<string>; onToggle: (id: string) => void }) {
  const { t } = useTranslation();
  const { cards, unplaced, width, height } = useMemo(() => cabling(entries, open), [entries, open]);
  const at = new Map(cards.map((c) => [c.id, c]));
  const lit = litCards(cards, at, rest.vlan);
  return (
    <>
      <div className="infra-scroll">
        <div className="infra-plan" style={{ width, height }}>
          <svg width={width} height={height} aria-hidden="true">
            {cards.map((c) => {
              const p = c.parent ? at.get(c.parent) : undefined;
              if (!p) return null;
              const [x1, y1, x2, y2] = [p.x + CARD_W, p.y + p.h / 2, c.x, c.y + c.h / 2];
              const mid = (x1 + x2) / 2;
              return (
                <path
                  key={c.id}
                  d={`M${x1} ${y1} C${mid} ${y1} ${mid} ${y2} ${x2} ${y2}`}
                  className={`${c.link?.wireless ? "is-wifi" : ""}${lit.has(c.id) ? "" : " is-dim"}`}
                />
              );
            })}
          </svg>
          {cards.map((c) => (
            <div
              key={c.id}
              className={`infra-card${lit.has(c.id) ? "" : " is-dim"}`}
              style={{ left: c.x, top: c.y, width: CARD_W, height: c.h }}
              data-testid={`infra-card-${c.id}`}
            >
              {c.entry ? (
                <button
                  type="button"
                  className="infra-head"
                  aria-pressed={rest.selected === c.entry.id}
                  onClick={() => rest.onSelect(c.entry?.id ?? "")}
                >
                  <span className="infra-line">
                    <Status e={c.entry} />
                    <strong className="infra-name" title={nameOf(c.entry, t)}>
                      {nameOf(c.entry, t)}
                    </strong>
                    <VlanDots vlans={c.entry.vlans} colour={rest.colour} />
                  </span>
                  <span className="muted small infra-name">
                    {[t(`infra.kind.${c.entry.kind}`), c.link ? linkText(c.link, t) : ""].filter(Boolean).join(" · ")}
                  </span>
                </button>
              ) : (
                <button type="button" className="infra-head" aria-expanded={c.open} onClick={() => onToggle(c.id)}>
                  <strong>
                    {c.open ? "▾" : "▸"} {t("infra.clients", { count: c.rows.length })}
                  </strong>
                  <span className="muted small">
                    {t(c.link?.wireless ? "infra.overWifi" : "infra.overCable")}
                  </span>
                </button>
              )}
              {c.open && c.rows.map((e) => <Row key={e.id} e={e} {...rest} />)}
            </div>
          ))}
        </div>
      </div>
      {unplaced.length > 0 && (
        <div className="infra-unplaced">
          <h3>{t("infra.unplaced")}</h3>
          <p className="muted small">{t("infra.unplacedHint")}</p>
          <div className="infra-chips">
            {unplaced.map((e) => (
              <Row key={e.id} e={e} {...rest} />
            ))}
          </div>
        </div>
      )}
    </>
  );
}

/** The cards that belong to the chosen VLAN: its members, the ports that carry it, and the way up. */
function litCards(cards: Card[], at: Map<string, Card>, vlan: number | null): Set<string> {
  if (vlan === null) return new Set(cards.map((c) => c.id));
  const lit = new Set<string>();
  for (const c of cards) {
    const member = [...(c.entry ? [c.entry] : []), ...c.rows].some((e) => e.vlans.includes(vlan));
    if (!member && !(c.entry !== null && carries(c.link, vlan))) continue;
    for (let up: Card | undefined = c; up && !lit.has(up.id); up = up.parent ? at.get(up.parent) : undefined)
      lit.add(up.id);
  }
  return lit;
}

/** The machines, each with the virtual machines and programs on it. */
function Hosts({ entries, ...rest }: Shared) {
  const { t } = useTranslation();
  const byId = new Map(entries.map((e) => [e.id, e]));
  const guests = (id: string) => entries.filter((e) => e.id !== id && carrier(e, byId).id === id);
  const hosts = entries
    .filter((e) => e.kind === "host")
    .sort((a, b) => guests(b.id).length - guests(a.id).length || nameOf(a, t).localeCompare(nameOf(b, t)));
  if (hosts.length === 0) return <p className="empty">{t("infra.noHosts")}</p>;
  return (
    <div className="infra-grid">
      {hosts.map((h) => {
        const on = guests(h.id);
        const dim = !inVlan(h, rest.vlan) && !on.some((e) => inVlan(e, rest.vlan));
        return (
          <article key={h.id} className={`card infra-box${dim ? " is-dim" : ""}`}>
            <Row e={h} {...rest} />
            <p className="muted small">{h.ips.join(", ") || t("infra.noAddress")}</p>
            {on.length === 0 ? (
              <p className="muted small">{t("infra.noGuests")}</p>
            ) : (
              <>
                <h3>{t("infra.guests", { count: on.length })}</h3>
                {on.map((e) => (
                  <Row key={e.id} e={e} {...rest} />
                ))}
              </>
            )}
          </article>
        );
      })}
    </div>
  );
}

/** The VLANs, each with everybody seen in it. A machine with several stands in each of them. */
function ByNetwork({ entries, networks, ...rest }: Shared & { networks: InfraNetwork[] }) {
  const { t } = useTranslation();
  return (
    <div className="infra-grid">
      {networks.map((n) => {
        const members = entries
          .filter((e) => e.vlans.includes(n.vlan))
          .sort((a, b) => nameOf(a, t).localeCompare(nameOf(b, t)));
        return (
          <article key={n.vlan} className={`card infra-box${rest.vlan === null || rest.vlan === n.vlan ? "" : " is-dim"}`}>
            <h3>
              <VlanDot vlan={n.vlan} colour={rest.colour} /> {n.name ?? "–"}
            </h3>
            <p className="muted small">
              {n.subnet ? t("infra.subnet", { subnet: n.subnet }) : t("infra.subnetUnknown")} ·{" "}
              {t("infra.members", { count: members.length })}
            </p>
            {members.map((e) => (
              <Row key={e.id} e={e} {...rest} />
            ))}
          </article>
        );
      })}
    </div>
  );
}

function Details({
  e,
  byId,
  map,
  colour,
  onClose,
}: {
  e: InfraEntry;
  byId: Map<string, InfraEntry>;
  map: InfraMapView;
  colour: Colours;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const host = e.host ? byId.get(e.host) : undefined;
  const netName = (v: number) => map.networks.find((n) => n.vlan === v)?.name ?? "";
  const facts: [string, string][] = [
    ["kind", t(`infra.kind.${e.kind}`) + (e.model ? ` · ${e.model}` : "")],
    ["host", host ? nameOf(host, t) : ""],
    ["ip", e.ips.join(", ")],
    ["mac", e.macs.join(", ")],
    ["services", e.nodes.join(", ")],
  ];
  return (
    <aside className="card infra-details" aria-label={t("infra.details")}>
      <div className="infra-line">
        <Status e={e} />
        <h3>{nameOf(e, t)}</h3>
        <VlanDots vlans={e.vlans} colour={colour} />
        <span className="spacer" />
        <button type="button" onClick={onClose}>
          {t("infra.close")}
        </button>
      </div>
      <dl>
        {facts
          .filter(([, v]) => v)
          .map(([k, v]) => (
            <div key={k}>
              <dt>{t(`infra.fact.${k}`)}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        {e.vlans.length > 0 && (
          <div>
            <dt>{t("infra.fact.vlans")}</dt>
            <dd>{e.vlans.map((v) => `${v} ${netName(v)}`.trim()).join(", ")}</dd>
          </div>
        )}
        {e.links.map((l, i) => (
          <div key={i}>
            <dt>{t("infra.fact.link")}</dt>
            <dd>
              {[byId.get(l.to)?.name, linkText(l, t), l.profile ? t("infra.profile", { name: l.profile }) : ""]
                .filter(Boolean)
                .join(" · ")}
            </dd>
          </div>
        ))}
      </dl>
      {e.inferred && <p className="muted small">{t("infra.inferred")}</p>}
    </aside>
  );
}

function Warnings({ map, onSelect }: { map: InfraMapView; onSelect: (id: string) => void }) {
  const { t } = useTranslation();
  if (map.warnings.length === 0) return null;
  return (
    <div className="infra-warnings">
      <h3>{t("infra.warnings")}</h3>
      <ul>
        {map.warnings.map((w) => (
          <li key={`${w.code}:${w.entry}:${w.other}`}>
            {t(`infra.warning.${w.code}`, { name: w.name, other: w.other ?? "" })}{" "}
            <button type="button" className="link" onClick={() => onSelect(w.entry)}>
              {t("infra.show")}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
