"""Proposals of a node action (D134 section 4, step S2): proposal kind ``node_action``.

A proposal usually names a capability of a tool node (``capability.execute``). A ``node_action``
proposal names one of a fixed list of the node's own whitelisted actions instead, with its exact
arguments under the proposal's hash. S2 holds one action: ``models.cancel_download`` (stopping a
download loses nothing: the node keeps the ``.part`` file and a later download resumes).

- **Who:** admins only (model actions are node-wide, D134 section 8.1), on the GUI (D43's door).
- **Ground:** what the card stops must have been shown by ``models.downloads`` in the same run
  and cited live (as ``STRUCTURAL`` in ``proposals.py``): a log or a page never names a target.
- **Texts:** what it does, who notices and the way back are the hub's own, in the person's language;
  only the reason is the model's.
- **The click:** the row is claimed and its hash checked by ``ProposalService.execute``; then
  the node's whitelist is checked, the hub's events must still show the download running, and the
  action goes to the node once (``sessions.dispatch``), recorded like the admin's own click on the
  node page. The node gets no proposal id: the same action from the GUI has none, and the hub's
  door is the guard.
"""

import re
from typing import Any

NODE_ACTION = "node_action"
CAPABILITY_KIND = "capability"
CANCEL = "models.cancel_download"
# the read tool that grounds a cancel (model_downloads.py; named here so tools.py can import this
# module without a cycle), and the kinds of a download (PROTOCOL.md, models.download target_kind)
DOWNLOADS = "models.downloads"
KINDS = ("model", "stt", "tts", "dialogue")

CANCEL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["model"],
    "properties": {
        "model": {
            "type": "string",
            "minLength": 1,
            "maxLength": 200,
            "description": "the model's name as models.downloads shows it",
        },
        "kind": {
            "type": "string",
            "enum": list(KINDS),
            "description": "the download's kind as models.downloads shows it (default model)",
        },
    },
}
CANCEL_DESCRIPTION = (
    "Stop a running model download on this node (admins only, on the person's click). The node "
    "keeps what it has loaded so far; a later download of the same file goes on from there. "
    "Only for a download models.downloads showed running in this run; give its model and kind."
)

# the actions a proposal may name, with their argument schema (D134: download, cancel, unload and
# delete; S2 only cancel)
ACTIONS: dict[str, dict[str, Any]] = {
    CANCEL: {"schema": CANCEL_SCHEMA, "description": CANCEL_DESCRIPTION},
}

_TEXTS: dict[str, dict[str, dict[str, str]]] = {
    CANCEL: {
        "en": {
            "effect": "The download of {model} ({kind}) on {node} is stopped. The part already "
            "loaded stays on the node.",
            "who_notices": "Whoever waits for {model}: it is not ready until a new download "
            "of it ends. Nothing else on {node} changes.",
            "way_back": "Start the download of the same file again (on the node's page or by "
            "the assistant's proposal): it goes on from the part already loaded.",
        },
        "de": {
            "effect": "Der Download von {model} ({kind}) auf {node} wird angehalten. Was schon "
            "geladen ist, bleibt auf dem Node.",
            "who_notices": "Wer auf {model} wartet: es ist erst bereit, wenn ein neuer Download "
            "davon fertig ist. Sonst ändert sich auf {node} nichts.",
            "way_back": "Den Download derselben Datei neu starten (auf der Seite des Nodes oder "
            "über einen Vorschlag des Assistenten): er macht beim schon geladenen Teil weiter.",
        },
    },
}


def offered(
    caller_admin: bool, nodes: list[tuple[str, str, dict[str, Any]]]
) -> list[dict[str, Any]]:
    """The node actions this caller may have proposed: one entry per connected node (``(id, name,
    config)``) whose whitelist allows the action, for an admin only."""
    if not caller_admin:
        return []
    out: list[dict[str, Any]] = []
    for node_id, name, config in nodes:
        allowed = config.get("allowed_actions", []) if isinstance(config, dict) else []
        for action, spec in ACTIONS.items():
            if action in allowed:
                out.append(
                    {
                        "node_id": node_id,
                        "node": name,
                        "capability": action,
                        "kind": NODE_ACTION,
                        "description": spec["description"],
                        "input_schema": spec["schema"],
                    }
                )
    return out


def texts(action: str, node: str, args: dict[str, Any], language: str | None) -> dict[str, str]:
    """The card's fixed sentences (effect, who notices, way back) in the person's language."""
    by_lang = _TEXTS[action]["de" if language == "de" else "en"]
    values = {"node": node, "model": str(args.get("model", "")), "kind": kind_of(args)}
    return {k: v.format(**values) for k, v in by_lang.items()}


def kind_of(args: dict[str, Any]) -> str:
    kind = args.get("kind")
    return kind if isinstance(kind, str) and kind else "model"


def _shown(word: str, text: str) -> bool:
    return bool(re.search(rf"(?<![\w.-]){re.escape(word)}(?![\w.-])", text))


def ground(node: str, args: dict[str, Any], sources: list[tuple[dict[str, Any], str]]) -> str:
    """Why the cited live results do not ground this cancel, or "". ``sources`` are the cited live
    results as (source, excerpt). One ``models.downloads`` result must show this download: a row
    with the node, the model and the kind, running."""
    model, kind = str(args.get("model", "")), kind_of(args)
    for source, excerpt in sources:
        if source.get("capability") != DOWNLOADS:
            continue
        for line in _rows(excerpt):
            if (
                line.get("node", "").lower() == node.lower()
                and line.get("model") == model
                and line.get("kind", "model") == kind
                and line.get("status") == "running"
            ):
                return ""
    return f"no cited {DOWNLOADS} result shows {model!r} ({kind}) running on {node}"


_ROW = re.compile(r"\{[^{}]*\}")
_FIELD = re.compile(r'"(node|model|kind|status)"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _rows(excerpt: str) -> list[dict[str, str]]:
    """The download rows of a (possibly cut) ``models.downloads`` excerpt: each flat ``{...}`` with
    its string fields. A row cut in half is not a row."""
    out = []
    for m in _ROW.finditer(excerpt or ""):
        fields = dict(_FIELD.findall(m.group(0)))
        if "model" in fields:
            out.append(fields)
    return out
