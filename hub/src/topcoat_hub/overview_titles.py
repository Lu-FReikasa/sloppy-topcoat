"""What a waiting thing is called on the Overview (#946): one line that says what a click does, in
the person's language ("Hold the Line: remove 3 lines"). Pure functions over the stored rows.

Three rules hold for every title: it never shows an internal name (``sheets.edit``, ``confirm``),
it never starts with a prompt of the hub's own ("[request from assistant …]"), and text somebody
else wrote (a goal, a question) is only quoted, cut to one line."""

import difflib
import re
from typing import Any

from topcoat_hub import (
    extensions,
    folder_releases,
    kb_proposals,
    node_actions,
    place_proposals,
    sheet_proposals,
    sheet_scope,
)
from topcoat_hub.models import Project
from topcoat_hub.project_base import INBOX_TITLES, is_inbox

MAX_TITLE = 200
# the system's inbox project under the name the Akten page shows it with (project.notAssigned)
NOT_ASSIGNED = {"en": "Not assigned", "de": "Nicht zugeordnet"}
QUOTE_CHARS = 110
# "[request from assistant …]", "[Message from the hub …]" in front of a run's text
_BRACKET = re.compile(r"^\s*(?:(?:Goal|Ziel|Task|Aufgabe):\s*)?\[[^\]]*\]\s*", re.I)

APPS = {
    "en": {
        "research": "Research",
        "dev": "Development",
        "admin": "Administration",
        "project": "Planning",
        "assistant": "the assistant",
        "sheets": "Sheets",
    },
    "de": {
        "research": "Recherche",
        "dev": "Entwicklung",
        "admin": "Administration",
        "project": "Planung",
        "assistant": "der Assistent",
        "sheets": "Sheets",
    },
}


def lang_of(language: str | None) -> str:
    return "de" if (language or "").lower().startswith("de") else "en"


def clip(text: Any, limit: int = MAX_TITLE) -> str:
    one = " ".join(str(text or "").split())
    return one if len(one) <= limit else one[: limit - 1].rstrip() + "…"


def akte(project: Project, lang: str) -> str:
    """The name of an Akte: the system's inbox project is none a person named."""
    return NOT_ASSIGNED[lang] if is_inbox(project) else project.title


def quote(text: Any, lang: str, limit: int = QUOTE_CHARS) -> str:
    left, right = ("„", "“") if lang == "de" else ("“", "”")
    return f"{left}{clip(text, limit)}{right}"


def app_name(key: str | None, lang: str) -> str:
    return APPS[lang].get(key or "", clip(key or "?", 40))


def without_prompt(text: Any) -> str:
    """The person's part of a run's title: the hub's bracketed heading is taken off (also one that
    was cut off before its closing bracket). Empty when nothing else is left."""
    out = str(text or "")
    while (cut := _BRACKET.sub("", out, count=1)) != out:
        out = cut
    if re.match(r"^\s*(?:(?:Goal|Ziel|Task|Aufgabe):\s*)?\[", out, re.I):
        return ""
    return clip(out)


# --- proposals of the agent ---------------------------------------------------------------------

_PROPOSAL = {
    "en": {
        "docker.restart": "{node}: restart the container {container}",
        "compose.restart": "{node}: restart the whole stack {project}",
        "service.restart": "{node}: restart the service {unit}",
        "repo.edit": "{repo}: change {path}",
        "repo.write": "{repo}: write {path}",
        "repo.apply_patch": "{repo}: apply a prepared change",
        "repo.reset": "{repo}: throw the workshop's changes away",
        "repo.commit": "{repo}: save the workshop's change",
        "repo.push": "{repo}: send the branch {branch} to GitHub",
        "desktop.guide": "{node}: be shown the way on your screen, step by step",
        node_actions.CANCEL: "{node}: stop the download of {model}",
        folder_releases.CAPABILITY: "{node}: allow reading the folder {path}",
    },
    "de": {
        "docker.restart": "{node}: den Container {container} neu starten",
        "compose.restart": "{node}: den ganzen Stack {project} neu starten",
        "service.restart": "{node}: den Dienst {unit} neu starten",
        "repo.edit": "{repo}: {path} ändern",
        "repo.write": "{repo}: {path} schreiben",
        "repo.apply_patch": "{repo}: eine vorbereitete Änderung übernehmen",
        "repo.reset": "{repo}: die Änderungen der Werkstatt verwerfen",
        "repo.commit": "{repo}: die Änderung der Werkstatt sichern",
        "repo.push": "{repo}: den Branch {branch} nach GitHub schicken",
        "desktop.guide": "{node}: dir den Weg am Bildschirm Schritt für Schritt zeigen lassen",
        node_actions.CANCEL: "{node}: den Download von {model} anhalten",
        folder_releases.CAPABILITY: "{node}: das Lesen des Ordners {path} erlauben",
    },
}
_WORDS: dict[str, dict[str, Any]] = {
    "en": {
        "removed": ("remove 1 line", "remove {n} lines"),
        "added": ("add 1 line", "add {n} lines"),
        "changed": ("change 1 line", "change {n} lines"),
        "transpose": "transpose by {n}",
        "capo": "capo {n}",
        "capo0": "without a capo",
        "kb_new": "{name}: create this page of the infrastructure notes",
        "kb_change": "{name}: rewrite this page of the infrastructure notes",
        "sheet": "Change a sheet",
        "sheet_scope": "Sheets: save what you ask for without a click for {days} days",
        "place": "{node}: open {path} at a suggested change",
        "place_settings": "{node}: open its settings page for a suggested change",
        "action": "{node}: a change waits for your decision",
    },
    "de": {
        "removed": ("1 Zeile entfernen", "{n} Zeilen entfernen"),
        "added": ("1 Zeile hinzufügen", "{n} Zeilen hinzufügen"),
        "changed": ("1 Zeile ändern", "{n} Zeilen ändern"),
        "transpose": "um {n} transponieren",
        "capo": "Kapo {n}",
        "capo0": "ohne Kapo",
        "kb_new": "{name}: diese Seite der Infrastruktur-Notizen anlegen",
        "kb_change": "{name}: diese Seite der Infrastruktur-Notizen neu schreiben",
        "sheet": "Ein Sheet ändern",
        "sheet_scope": "Sheets: {days} Tage lang speichern, was du verlangst, ohne Klick",
        "place": "{node}: {path} an der Stelle einer vorgeschlagenen Änderung öffnen",
        "place_settings": "{node}: die Einstellungsseite für eine vorgeschlagene Änderung öffnen",
        "action": "{node}: eine Änderung wartet auf deine Entscheidung",
    },
}


def _count(lang: str, word: str, n: int) -> str:
    one, many = _WORDS[lang][word]
    return one if n == 1 else many.format(n=n)


def sheet_change(edits: list[dict[str, Any]], lang: str) -> str:
    """What the edits of a sheet do: "remove 3 lines, capo 2"."""
    removed = added = changed = 0
    out: list[str] = []
    for e in edits:
        kind = e.get("kind")
        if kind == "transpose":
            out.append(_WORDS[lang]["transpose"].format(n=f"{int(e.get('semitones') or 0):+d}"))
        elif kind == "capo":
            n = int(e.get("capo") or 0)
            out.append(_WORDS[lang]["capo" if n else "capo0"].format(n=n))
        elif kind == "replace":
            old, new = str(e.get("old") or "").splitlines(), str(e.get("new") or "").splitlines()
            for op, a, b, c, d in difflib.SequenceMatcher(None, old, new, False).get_opcodes():
                if op == "equal":
                    continue
                both = min(b - a, d - c)
                changed += both
                removed += b - a - both
                added += d - c - both
    counts = (("removed", removed), ("added", added), ("changed", changed))
    return ", ".join([_count(lang, word, n) for word, n in counts if n] + out)


def proposal(p: dict[str, Any], lang: str) -> str:
    """The title of an agent's proposal (``proposals.view``)."""
    given = p.get("input") or {}
    kind, cap, node = p.get("kind"), str(p.get("capability") or ""), str(p.get("node") or "?")
    words = _WORDS[lang]
    if (found := extensions.card(str(kind or ""))) is not None:  # D156
        return clip(found[1].title(given, str(p.get("preview") or ""), lang))
    if kind == sheet_proposals.SHEET_EDIT:
        # the diff's first line names the sheet as it was when the card was made
        head = str(p.get("preview") or "").split("\n", 1)[0]
        name = head.removeprefix("--- ").removesuffix(" (now)") if head.startswith("--- ") else ""
        what = sheet_change(list(given.get("edits") or []), lang)
        return clip(f"{name}: {what}" if name and what else name or words["sheet"])
    if kind == sheet_scope.SHEET_SCOPE:
        return words["sheet_scope"].format(days=given.get("days") or sheet_scope.DAYS)
    if kind == kb_proposals.KB_CHANGE:
        key = "kb_change" if given.get("base_version") else "kb_new"
        return clip(words[key].format(name=given.get("name") or "?"))
    if kind == place_proposals.OPEN_PLACE:  # the click opens, it changes nothing (D139 item 4)
        key = "place" if given.get("path") else "place_settings"
        return clip(words[key].format(node=node, path=clip(given.get("path"), 80)))
    known = _PROPOSAL[lang].get(cap)
    if known is not None:
        values = {k: clip(v, 80) for k, v in given.items() if isinstance(v, str | int)}
        try:
            return clip(known.format(**{**values, "node": node}))
        except KeyError:
            pass  # the input lacks what the sentence names
    effect = clip(p.get("effect"))
    # an action this list does not know is told by the card's own sentence, never by its name
    if effect and cap not in effect:
        return clip(f"{node}: {effect}")
    return words["action"].format(node=node)


# --- change sets --------------------------------------------------------------------------------

_CALL = {
    "en": {
        "project.create": "New case {title}",
        "project.duplicate": "{target}: make a copy",
        "project.update": "{target}: change the case",
        "project.move": "{target}: move the case",
        "project.close": "{target}: close the case",
        "project.reopen": "{target}: open the case again",
        "project.merge": "{target}: merge into {into}",
        "project.node.create": "{target}: new entry {title}",
        "project.node.update": "{target}: change the entry",
        "project.node.move": "{target}: move the entry",
        "project.node.complete": "{target}: mark as done",
        "project.node.claim": "{target}: start working on it",
        "project.node.reschedule": "{target}: move in time",
        "project.report.add": "{target}: add the report {title}",
        "project.request.send": "{target}: send a request",
        "project.order.draft": "{target}: prepare an order",
        "project.batch.propose": "{target}: start {tasks}",
        "project.relation.add": "{target}: relate two entries",
        "project.relation.end": "End a relation between two entries",
        "project.label.add": "{target}: put a label on",
        "project.label.detach": "{target}: take a label off",
        "project.reminder.add": "{target}: add a reminder",
        "project.reminder.cancel": "Cancel a reminder",
        "project.view.save": "{target}: save a view",
    },
    "de": {
        "project.create": "Neue Akte {title}",
        "project.duplicate": "{target}: eine Kopie anlegen",
        "project.update": "{target}: die Akte ändern",
        "project.move": "{target}: die Akte verschieben",
        "project.close": "{target}: die Akte schließen",
        "project.reopen": "{target}: die Akte wieder öffnen",
        "project.merge": "{target}: mit {into} zusammenführen",
        "project.node.create": "{target}: neuer Eintrag {title}",
        "project.node.update": "{target}: den Eintrag ändern",
        "project.node.move": "{target}: den Eintrag verschieben",
        "project.node.complete": "{target}: als erledigt markieren",
        "project.node.claim": "{target}: mit der Arbeit beginnen",
        "project.node.reschedule": "{target}: zeitlich verschieben",
        "project.report.add": "{target}: den Bericht {title} hinzufügen",
        "project.request.send": "{target}: eine Anfrage senden",
        "project.order.draft": "{target}: einen Auftrag vorbereiten",
        "project.batch.propose": "{target}: {tasks} starten",
        "project.relation.add": "{target}: zwei Einträge verknüpfen",
        "project.relation.end": "Eine Verknüpfung zweier Einträge beenden",
        "project.label.add": "{target}: ein Label setzen",
        "project.label.detach": "{target}: ein Label entfernen",
        "project.reminder.add": "{target}: eine Erinnerung hinzufügen",
        "project.reminder.cancel": "Eine Erinnerung absagen",
        "project.view.save": "{target}: eine Ansicht speichern",
    },
}
CALLS = frozenset(_CALL["en"])
_SET: dict[str, dict[str, Any]] = {
    "en": {
        "akte": "Cases",
        "new1": "new entry {title}",
        "new": ("1 new entry", "{n} new entries"),
        "change": ("1 change", "{n} changes"),
        "tasks": ("1 task", "{n} tasks"),
    },
    "de": {
        "akte": "Akten",
        "new1": "neuer Eintrag {title}",
        "new": ("1 neuer Eintrag", "{n} neue Einträge"),
        "change": ("1 Änderung", "{n} Änderungen"),
        "tasks": ("1 Aufgabe", "{n} Aufgaben"),
    },
}


def _number(lang: str, word: str, n: int) -> str:
    one, many = _SET[lang][word]
    return one if n == 1 else many.format(n=n)


def _shown(name: str | None, lang: str, in_inbox: bool = False) -> str | None:
    """A name a prepared call was given: the inbox project's stored title is not shown, also not in
    front of the number of one of its entries ("Inbox 3")."""
    for stored in INBOX_TITLES.values():
        if name == stored or (in_inbox and name and name.startswith(f"{stored} ")):
            return NOT_ASSIGNED[lang] + name[len(stored) :]
    return name


def change_set(row: Any, akte: str | None, lang: str) -> str:
    """The title of a change set: the prepared call by name, else how much of what in which Akte."""
    ops = [o for o in (row.operations or []) if isinstance(o, dict)]
    if len(ops) == 1 and ops[0].get("op") == "call":
        first = (row.preview or [{}])[0]
        call = first.get("call") or {}
        fields = call.get("fields") or {}
        tasks = fields.get("tasks")
        text = _CALL[lang].get(str(ops[0].get("capability")))
        if text is None:
            return clip(f"{akte or _SET[lang]['akte']}: {_number(lang, 'change', 1)}")
        target = _shown(call.get("target"), lang, akte == NOT_ASSIGNED[lang])
        return clip(
            text.format(
                target=clip(target or akte or _SET[lang]["akte"], 80),
                title=quote(fields.get("title"), lang),
                into=quote(_shown(fields.get("into"), lang), lang, 60),
                tasks=_number(lang, "tasks", len(tasks) if isinstance(tasks, list) else 1),
            )
        )
    new = [o for o in ops if o.get("op") == "create_node"]
    other = len(ops) - len(new)
    parts = []
    if len(new) == 1:
        parts.append(_SET[lang]["new1"].format(title=quote(new[0].get("title"), lang)))
    elif new:
        parts.append(_number(lang, "new", len(new)))
    if other:
        parts.append(_number(lang, "change", other))
    return clip(f"{akte or _SET[lang]['akte']}: {', '.join(parts)}")


# --- the other kinds ----------------------------------------------------------------------------

_LINE: dict[str, dict[str, Any]] = {
    "en": {
        "order": "Release the order {goal} for {repo}",
        "request": "Let {app} work on {topic}",
        "suggestion": "New task from {app}: {topic}",
        "fix": "Roll out the fix for {number} {title}",
        "memory_question": "Which of your notes is right?",
        "memory_unconfirmed": "Is this still true: {note}",
        "memory_add": "Remember this: {text}",
        "memory_change": "Change a note to {text}",
        "memory_remove": "Forget this: {text}",
        "memory_pin": "Always keep in mind: {text}",
        "memory_unpin": "No longer always keep in mind: {text}",
        "memory_kb_edit": "Change a note file: {text}",
        "confidential": "{akte}: something waits for you in this confidential case",
        "task_failed": "Failed: {title}",
        "task_failed_blank": "A task of {app} failed",
        "order_failed": "An order failed: {title}",
        "order_waiting": "An order has a question back: {title}",
        "handover_failed": "A hand-over failed: {title}",
        "review_error": "A second look found a mistake in an answer",
        "fix_blocked": "The drafts of a fix keep failing: {title}",
        "project_reminder": "Reminder: {title}",
        "project_digest": ("1 task is overdue", "{n} tasks are overdue"),
        "task_done_blank": "A task of {app} is done",
        "tasks_resumed": "Work continues: {title}",
        "research_done": "Your research is done: {title}",
        "research_failed": "A research failed: {title}",
        "run_blank": "A task of {app}",
        "run_confidential": "Work in the confidential case {akte}",
        "run_test": "Test the fix for {number} {title}",
        "run_rollout": "Roll out the fix for {number} {title}",
        "run_digest": ("Take notes from 1 chat", "Take notes from {n} chats"),
    },
    "de": {
        "order": "Den Auftrag {goal} für {repo} freigeben",
        "request": "{app} an {topic} arbeiten lassen",
        "suggestion": "Neue Aufgabe von {app}: {topic}",
        "fix": "Den Fix für {number} {title} ausrollen",
        "memory_question": "Welche deiner Notizen stimmt?",
        "memory_unconfirmed": "Stimmt das noch: {note}",
        "memory_add": "Das merken: {text}",
        "memory_change": "Eine Notiz ändern zu {text}",
        "memory_remove": "Das vergessen: {text}",
        "memory_pin": "Immer im Blick behalten: {text}",
        "memory_unpin": "Nicht mehr immer im Blick behalten: {text}",
        "memory_kb_edit": "Eine Notizdatei ändern: {text}",
        "confidential": "{akte}: in dieser vertraulichen Akte wartet etwas auf dich",
        "task_failed": "Fehlgeschlagen: {title}",
        "task_failed_blank": "Eine Aufgabe ist fehlgeschlagen ({app})",
        "order_failed": "Ein Auftrag ist fehlgeschlagen: {title}",
        "order_waiting": "Ein Auftrag hat eine Rückfrage: {title}",
        "handover_failed": "Eine Übergabe ist fehlgeschlagen: {title}",
        "review_error": "Ein zweiter Blick fand einen Fehler in einer Antwort",
        "fix_blocked": "Die Entwürfe eines Fixes scheitern immer wieder: {title}",
        "project_reminder": "Erinnerung: {title}",
        "project_digest": ("1 Aufgabe ist überfällig", "{n} Aufgaben sind überfällig"),
        "task_done_blank": "Eine Aufgabe ist fertig ({app})",
        "tasks_resumed": "Es geht weiter: {title}",
        "research_done": "Deine Recherche ist fertig: {title}",
        "research_failed": "Eine Recherche ist fehlgeschlagen: {title}",
        "run_blank": "Eine Aufgabe ({app})",
        "run_confidential": "Arbeit in der vertraulichen Akte {akte}",
        "run_test": "Den Fix für {number} {title} testen",
        "run_rollout": "Den Fix für {number} {title} ausrollen",
        "run_digest": ("Notizen aus 1 Chat ziehen", "Notizen aus {n} Chats ziehen"),
    },
}


def confidential(akte: str, lang: str) -> str:
    return clip(_LINE[lang]["confidential"].format(akte=akte))


def message(node: Any, lang: str) -> str:
    """The title of a message between the applications that waits for a click."""
    payload = node.payload or {}
    line = _LINE[lang]
    if node.message_type == "project.order":
        goal = (payload.get("spec") or {}).get("goal") or node.title
        return clip(line["order"].format(goal=quote(goal, lang), repo=payload.get("repo") or "?"))
    if (node.message_type or "").endswith(".proposal"):
        topic = quote(payload.get("title") or node.title, lang)
        return clip(line["suggestion"].format(app=app_name(node.source_app, lang), topic=topic))
    topic = quote(payload.get("topic") or node.title, lang)
    return clip(line["request"].format(app=app_name(node.target_app, lang), topic=topic))


def fix(number: str, title: str, lang: str) -> str:
    return clip(_LINE[lang]["fix"].format(number=number, title=title))


def memory_question(origin: str, context: dict[str, Any], lang: str) -> str:
    if question := clip(context.get("question")):
        return question
    candidates = context.get("candidates") or []
    if origin == "unconfirmed" and candidates:
        note = quote(candidates[0].get("text"), lang)
        return clip(_LINE[lang]["memory_unconfirmed"].format(note=note))
    return _LINE[lang]["memory_question"]


def memory_proposal(p: Any, lang: str) -> str:
    text = p.text or (p.diff or {}).get("after") or (p.diff or {}).get("before") or p.reason
    line = _LINE[lang].get(f"memory_{p.action}", _LINE[lang]["memory_change"])
    return clip(line.format(text=quote(text, lang)))


# the producers' English or German prefixes of an item's title (the kind says the same)
_PREFIX = re.compile(
    r"^(?:Fix blocked|Sub-task blocked|Teilaufgabe blockiert|Hand-over failed|Answer):\s*"
)


def inbox_item(kind: str, title: str, application: str, lang: str) -> str:
    """The title of something the inbox keeps (a failure, a reminder, a result)."""
    line = _LINE[lang]
    said = without_prompt(_PREFIX.sub("", title))
    if kind == "review_error":
        return str(line["review_error"])
    if kind == "project_digest":
        n = int((re.match(r"\d+", title) or [0])[0])
        one, many = line["project_digest"]
        return one if n == 1 else many.format(n=n)
    if not said:
        blank = "task_failed_blank" if kind.endswith("_failed") else "task_done_blank"
        return clip(str(line[blank]).format(app=app_name(application, lang)))
    if kind == "tasks_resumed":
        said = re.sub(r"^\d+ task\(s\) continue(?:: )?", "", said) or said
    return clip(str(line[kind]).format(title=said)) if kind in line else said


# --- what runs (overview_running.py) ------------------------------------------------------------


def run(title: Any, application: str, lang: str) -> str:
    """What a task or a program works on, in the person's part of its title."""
    said = clip(without_prompt(title))
    return said or _LINE[lang]["run_blank"].format(app=app_name(application, lang))


def confidential_run(akte: str, lang: str) -> str:
    return clip(_LINE[lang]["run_confidential"].format(akte=akte))


def fix_run(rolling_out: bool, number: str, title: str, lang: str) -> str:
    line = _LINE[lang]["run_rollout" if rolling_out else "run_test"]
    return clip(line.format(number=number, title=title))


def digest_run(chats: int, lang: str) -> str:
    one, many = _LINE[lang]["run_digest"]
    return str(one if chats == 1 else many.format(n=chats))
