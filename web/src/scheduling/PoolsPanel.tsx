import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import type { ApiClient } from "../api/client";
import { describeError, toActionError } from "../errors";
import { DEFAULT_RESIDENT_PRIORITY } from "../pressure";
import type { PoolNode, PoolsView } from "../types";
import { onPolicyReplaced } from "./policyReplaced";

const KINDS = ["chat", "embedding", "rerank", "tts", "stt", "vision"];
/** The label of the option that shows what the hub found out about the kind (not set by hand). */
const KIND_SOURCE_LABEL: Record<string, string> = {
  detected: "pools.kindDetected",
  proven: "pools.kindProven",
  gguf: "pools.kindGguf",
};
/** The hub takes a limit of 1 to 16 loaded models; an empty field is no limit. */
const LIMIT = /^([1-9]|1[0-6])?$/;
type PoolModel = PoolNode["models"][number];

/** Per node, which models programs may use (PRG-00 R1). All switched on = no pool for that node.
 *  Also the default of the pool, how many models a node holds at once and the kinds set by hand. */
export function PoolsPanel({ api }: { api: ApiClient }) {
  const { t, i18n } = useTranslation();
  const [view, setView] = useState<PoolsView | null>(null);
  // node -> models switched on; only filled for nodes the admin touched
  const [draft, setDraft] = useState<Record<string, Set<string>>>({});
  // node -> text of the "most models at once" field ("" = no limit); model -> kinds set by hand
  // (null = what the hub found); both only for what the admin touched
  const [limits, setLimits] = useState<Record<string, string>>({});
  const [kinds, setKinds] = useState<Record<string, string[] | null>>({});
  // node -> house model ("" = none) and node -> worker, only what the admin touched
  const [house, setHouse] = useState<Record<string, string>>({});
  const [workers, setWorkers] = useState<Record<string, boolean>>({});
  // node -> house model on demand (loaded when work comes, not kept loaded)
  const [onDemand, setOnDemand] = useState<Record<string, boolean>>({});
  // the house order the admin set by "First" (null: unchanged; the hub keeps the stored one)
  const [order, setOrder] = useState<string[] | null>(null);
  // the tags the list is filtered by (a model shows when it has all of them)
  const [filter, setFilter] = useState<string[]>([]);
  // words a model's name or tags must contain (2026-12-18d: search and a choice, not 50 buttons)
  const [query, setQuery] = useState("");
  const [state, setState] = useState<"idle" | "saved" | string>("idle");
  const [probing, setProbing] = useState<string | null>(null); // "node/model" being tested

  /** Show what is stored; whatever was changed here and not saved is gone. */
  const showStored = useCallback((v: PoolsView) => {
    setView(v);
    setDraft({});
    setLimits({});
    setKinds({});
    setHouse({});
    setWorkers({});
    setOnDemand({});
    setOrder(null);
  }, []);
  useEffect(() => {
    const load = () =>
      void api
        .getPools()
        .then(showStored, (err: unknown) => setState(describeError(toActionError(err), t, i18n)));
    load();
    return onPolicyReplaced(() => {
      setState("idle"); // what was refused or saved here is not what the card shows any more
      load();
    });
  }, [api, showStored, t, i18n]);

  if (!view) return null;

  const current = (node: string): Set<string> =>
    draft[node] ??
    new Set(
      view.nodes
        .find((n) => n.node === node)
        ?.models.filter((m) => m.available)
        .map((m) => m.name),
    );

  const toggle = (node: string, model: string) => {
    const next = new Set(current(node));
    if (next.has(model)) next.delete(model);
    else next.add(model);
    setDraft({ ...draft, [node]: next });
  };

  const houseOf = (node: string): string =>
    house[node] ?? view.nodes.find((n) => n.node === node)?.house ?? "";
  // the nodes with a house model in the house order: the stored ranks, or the order set by "First"
  const houseOrder = (): string[] =>
    order ??
    view.nodes
      .filter((n) => n.house_rank != null)
      .sort((a, b) => (a.house_rank ?? 0) - (b.house_rank ?? 0))
      .map((n) => n.node);
  const rankOf = (node: string): number | null => {
    const i = houseOrder().indexOf(node);
    return i < 0 ? null : i + 1;
  };
  const putFirst = (node: string) =>
    setOrder([node, ...houseOrder().filter((n) => n !== node)]);
  const workerOf = (node: string): boolean =>
    workers[node] ?? view.nodes.find((n) => n.node === node)?.worker ?? false;
  const onDemandOf = (node: string): boolean =>
    onDemand[node] ??
    view.nodes.find((n) => n.node === node)?.on_demand ??
    false;
  const allTags = [
    ...new Set(
      view.nodes.flatMap((n) => n.models.flatMap((m) => m.tags ?? [])),
    ),
  ].sort();
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = (m: { name: string; tags?: string[] }) => {
    const tags = m.tags ?? [];
    const text = `${m.name} ${tags.join(" ")}`.toLowerCase();
    return (
      filter.every((f) => tags.includes(f)) &&
      words.every((w) => text.includes(w))
    );
  };

  const limitOf = (node: string): string =>
    limits[node] ??
    String(view.nodes.find((n) => n.node === node)?.max_loaded ?? "");

  const kindsByHand = (m: PoolModel): string[] | null => {
    const touched = kinds[m.name];
    return touched !== undefined ? touched : m.kinds_source === "manual" ? m.kinds : null;
  };
  const kindNames = (list: string[]): string =>
    list.map((k) => t(`pools.kind.${k}`, { defaultValue: k })).join(", ");

  /** Why this cannot be saved, in a sentence; asked before anything is sent. */
  const refusal = (): string | null => {
    for (const n of view.nodes) {
      if (n.models.length > 0 && current(n.node).size === 0)
        return t("pools.nothingOn", { node: n.node });
      if (!LIMIT.test(limitOf(n.node).trim())) return t("pools.limitBad", { node: n.node });
    }
    const without = Object.entries(kinds).find(([, list]) => list?.length === 0);
    return without ? t("pools.kindNone", { model: without[0] }) : null;
  };

  const proofText = (value: boolean | null): string =>
    t(
      value === null
        ? "pools.proofUnknown"
        : value
          ? "pools.proofYes"
          : "pools.proofNo",
    );

  async function probe(node: string, model: string) {
    setProbing(`${node}/${model}`);
    try {
      await api.runModelProbes(model, node);
      setView(await api.getPools()); // what was changed here and not saved stays
      setState("idle");
    } catch (err) {
      setState(describeError(toActionError(err), t, i18n));
    } finally {
      setProbing(null);
    }
  }

  async function save() {
    const refused = refusal();
    if (refused) return setState(refused);
    // every model on is no pool: the node offers all of its models
    const pools: Record<string, string[]> = {};
    for (const n of view?.nodes ?? []) {
      const on = current(n.node);
      const all = n.models.map((m) => m.name);
      if (on.size < all.length)
        pools[n.node] = all.filter((m) => on.has(m));
    }
    try {
      let next = await api.putPools(pools);
      if (Object.keys(limits).length > 0) {
        const maxLoaded: Record<string, number> = {};
        for (const n of next.nodes) {
          const text = limitOf(n.node).trim();
          if (text !== "") maxLoaded[n.node] = Number(text);
        }
        next = await api.putMaxLoaded(maxLoaded);
      }
      if (Object.keys(kinds).length > 0) {
        // what was set by hand stays, what the admin touched is replaced (or cleared)
        const byHand: Record<string, string[]> = {};
        for (const n of next.nodes)
          for (const m of n.models)
            if (m.kinds_source === "manual") byHand[m.name] = m.kinds;
        for (const [model, list] of Object.entries(kinds)) {
          if (list) byHand[model] = list;
          else delete byHand[model];
        }
        next = await api.putModelKinds(byHand);
      }
      if (
        Object.keys(house).length > 0 ||
        Object.keys(workers).length > 0 ||
        Object.keys(onDemand).length > 0 ||
        order
      ) {
        const chosen: Record<string, string> = {};
        const working: string[] = [];
        const lazy: string[] = [];
        for (const n of next.nodes) {
          if (houseOf(n.node)) chosen[n.node] = houseOf(n.node);
          if (workerOf(n.node)) working.push(n.node);
          if (houseOf(n.node) && onDemandOf(n.node)) lazy.push(n.node);
        }
        // the order names only nodes that keep a house model; new ones follow on the hub
        const ranked = order ? order.filter((n) => chosen[n]) : undefined;
        next = await api.putHouse(chosen, working, ranked, lazy);
        // the house model stays loaded: it is the node's resident; the one it replaces is not
        // (an on-demand node holds no resident; the hub keeps that in step itself)
        for (const n of view?.nodes ?? []) {
          const before = n.house ?? "";
          const after = houseOf(n.node);
          if (!n.node_id || before === after) continue;
          if (before) await api.deleteResident(n.node_id, before);
          if (after && !onDemandOf(n.node))
            await api.putResident(n.node_id, after, {
              priority: DEFAULT_RESIDENT_PRIORITY,
              auto_reload: true,
            });
        }
      }
      showStored(next);
      setState("saved");
    } catch (err) {
      setState(describeError(toActionError(err), t, i18n));
    }
  }

  // a node that reports no models has nothing to choose here (a tools node, a sleeping one)
  const listed = view.nodes.filter((n) => n.models.length > 0);

  return (
    <section className="card" data-testid="pools">
      <h2>{t("pools.title")}</h2>
      <p className="muted small">{t("pools.hint")}</p>
      <p className="muted small">{t("pools.houseHint")}</p>
      {allTags.length > 0 && (
        <div
          className="tag-filter"
          role="group"
          aria-label={t("pools.tagFilter")}
        >
          <input
            type="search"
            aria-label={t("pools.search")}
            placeholder={t("pools.search")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <select
            aria-label={t("pools.addTag")}
            value=""
            onChange={(e) =>
              e.target.value && setFilter([...filter, e.target.value])
            }
          >
            <option value="">{t("pools.addTag")}</option>
            {allTags
              .filter((tag) => !filter.includes(tag))
              .map((tag) => (
                <option key={tag} value={tag}>
                  {tag}
                </option>
              ))}
          </select>
          {filter.map((tag) => (
            <button
              key={tag}
              type="button"
              className="tag-chip on"
              aria-label={t("pools.removeTag", { tag })}
              onClick={() => setFilter(filter.filter((f) => f !== tag))}
            >
              {tag} ×
            </button>
          ))}
        </div>
      )}
      {view.nodes.length > 0 && listed.length === 0 && (
        <p className="muted small">{t("pools.noModels")}</p>
      )}
      {listed.map((n) => {
        const on = current(n.node);
        const total = n.models.length;
        const limitOk = LIMIT.test(limitOf(n.node).trim());
        return (
          <div key={n.node} data-testid={`pool-${n.node}`}>
            <h3>
              {n.node}
              {!n.connected && (
                <span className="muted small">
                  {" "}
                  ({t("pools.disconnected")})
                </span>
              )}
            </h3>
            <p className="muted small">
              {on.size === total
                ? t("pools.everyModel")
                : on.size === 0
                  ? t("pools.nothingOn", { node: n.node })
                  : t("pools.poolOf", { count: on.size, total })}
            </p>
            <label className="form-grid">
              <span>{t("pools.house")}</span>
              <select
                value={houseOf(n.node)}
                onChange={(e) =>
                  setHouse({ ...house, [n.node]: e.target.value })
                }
                aria-label={`${n.node}: ${t("pools.house")}`}
              >
                <option value="">{t("pools.houseNone")}</option>
                {n.models
                  .filter((m) => m.kinds.includes("chat"))
                  .map((m) => (
                    <option key={m.name} value={m.name}>
                      {m.name}
                    </option>
                  ))}
              </select>
            </label>
            {houseOf(n.node) && n.house && (
              <p className="muted small">
                {rankOf(n.node) != null &&
                  t("pools.houseRank", { rank: rankOf(n.node) })}{" "}
                {rankOf(n.node) !== 1 && (
                  <button
                    type="button"
                    onClick={() => putFirst(n.node)}
                    aria-label={t("pools.houseFirstLabel", {
                      node: n.node,
                    })}
                  >
                    {t("pools.houseFirst")}
                  </button>
                )}
              </p>
            )}
            <label className="check">
              <input
                type="checkbox"
                checked={workerOf(n.node)}
                onChange={(e) =>
                  setWorkers({ ...workers, [n.node]: e.target.checked })
                }
                aria-label={`${n.node}: ${t("pools.worker")}`}
              />{" "}
              {t("pools.worker")}
            </label>
            {houseOf(n.node) && (
              <label className="check">
                <input
                  type="checkbox"
                  checked={onDemandOf(n.node)}
                  onChange={(e) =>
                    setOnDemand({ ...onDemand, [n.node]: e.target.checked })
                  }
                  aria-label={`${n.node}: ${t("pools.onDemand")}`}
                />{" "}
                {/* one box: beside the checkbox the hint goes on in the line of its text */}
                <span>
                  {t("pools.onDemand")}{" "}
                  <span className="muted small">
                    {t("pools.onDemandHint")}
                  </span>
                </span>
              </label>
            )}
            <label className="form-grid">
              <span>{t("pools.maxLoaded")}</span>
              <input
                inputMode="numeric"
                aria-invalid={!limitOk}
                placeholder={t("pools.noLimit")}
                value={limitOf(n.node)}
                onChange={(e) =>
                  setLimits({ ...limits, [n.node]: e.target.value })
                }
                aria-label={`${n.node}: ${t("pools.maxLoaded")}`}
              />
            </label>
            <div className="actions">
              <button
                type="button"
                onClick={() =>
                  setDraft({
                    ...draft,
                    [n.node]: new Set(n.models.map((m) => m.name)),
                  })
                }
              >
                {t("pools.allOn")}
              </button>
              <button
                type="button"
                onClick={() => setDraft({ ...draft, [n.node]: new Set() })}
              >
                {t("pools.allOff")}
              </button>
            </div>
            <ul className="plain">
              {n.models.filter(shown).map((m) => (
                <li key={m.name}>
                  <label>
                    <input
                      type="checkbox"
                      checked={on.has(m.name)}
                      aria-label={`${n.node}: ${m.name} ${t("pools.available")}`}
                      onChange={() => toggle(n.node, m.name)}
                    />{" "}
                    {m.name}
                  </label>{" "}
                  <select
                    value={kindsByHand(m) ? "manual" : ""}
                    onChange={(e) =>
                      setKinds({ ...kinds, [m.name]: e.target.value ? m.kinds : null })
                    }
                    aria-label={`${m.name}: ${t("pools.kindLabel")}`}
                  >
                    <option value="">
                      {t(KIND_SOURCE_LABEL[m.kinds_found_source] ?? "pools.kindDetected", {
                        kinds: kindNames(m.kinds_found),
                      })}
                    </option>
                    <option value="manual">{t("pools.kindManual")}</option>
                  </select>{" "}
                  {kindsByHand(m) && (
                    <span
                      className="kind-choice"
                      role="group"
                      aria-label={`${m.name}: ${t("pools.kindManual")}`}
                    >
                      {KINDS.map((k) => (
                        <label key={k} className="check">
                          <input
                            type="checkbox"
                            checked={kindsByHand(m)!.includes(k)}
                            onChange={(e) =>
                              setKinds({
                                ...kinds,
                                [m.name]: KINDS.filter((x) =>
                                  x === k ? e.target.checked : kindsByHand(m)!.includes(x),
                                ),
                              })
                            }
                          />{" "}
                          {kindNames([k])}
                        </label>
                      ))}
                    </span>
                  )}{" "}
                  {n.connected && (
                    <button
                      type="button"
                      title={t(m.available ? "pools.probeHint" : "pools.probeNotSaved")}
                      disabled={!m.available || probing === `${n.node}/${m.name}`}
                      onClick={() => void probe(n.node, m.name)}
                      aria-label={`${n.node}: ${m.name} ${t("pools.probe")}`}
                    >
                      {probing === `${n.node}/${m.name}`
                        ? t("pools.probing")
                        : t("pools.probe")}
                    </button>
                  )}{" "}
                  {m.capabilities && (
                    <span
                      className="muted small"
                      data-testid={`proof-${m.name}`}
                    >
                      {t("pools.proof", {
                        tools: proofText(m.capabilities.tools),
                        embedding: proofText(m.capabilities.embedding),
                      })}
                    </span>
                  )}{" "}
                  <span className="muted small">
                    {m.loaded && ` · ${t("pools.loaded")}`}
                    {m.size_mb != null &&
                      ` · ${(m.size_mb / 1024).toFixed(1)} GB`}
                    {m.tps != null &&
                      ` · ${t("pools.speed", { tps: m.tps })}`}
                  </span>
                  {(m.tags ?? []).length > 0 && (
                    <span
                      className="tag-row"
                      data-testid={`tags-${n.node}-${m.name}`}
                    >
                      {(m.tags ?? []).map((tag) => (
                        <span key={tag} className="tag-chip small">
                          {tag}
                        </span>
                      ))}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        );
      })}
      <div className="actions">
        <button type="button" className="primary" onClick={() => void save()}>
          {t("pools.save")}
        </button>
        {state === "saved" && (
          <span className="muted small" role="status">
            {t("pools.saved")}
          </span>
        )}
      </div>
      {state !== "idle" && state !== "saved" && (
        <p className="bad" role="alert">
          {state}
        </p>
      )}
    </section>
  );
}
