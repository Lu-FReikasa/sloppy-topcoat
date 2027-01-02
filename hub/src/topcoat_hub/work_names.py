"""What the machines do for the hub, in words (D153). The gateway notes each request with a short
label of the code (``place``, ``digest_check``); here is the sentence a person reads instead.
``test_running_work.py`` reads the labels out of the source, so none stays without a name."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Name:
    en: str
    de: str
    # nobody waits for it: listed under "In the background"
    background: bool = True


NAMES: dict[str, Name] = {
    # what a person waits for
    "chat": Name("A request over the API", "Eine Anfrage über die API", False),
    "agent": Name("An agent works", "Ein Agent arbeitet", False),
    "block": Name("A step of a program", "Ein Schritt eines Programms", False),
    "incognito": Name("Incognito chat", "Inkognito-Chat", False),
    "check_plan": Name("Plan a check for the chat", "Eine Prüfung für den Chat planen", False),
    "check_verdict": Name("Word a check's result", "Ein Prüfergebnis formulieren", False),
    "route": Name("Find the right employee", "Den passenden Mitarbeiter finden", False),
    "brief": Name("Write an order", "Einen Auftrag schreiben", False),
    "issue": Name("Write up an issue", "Ein Issue ausformulieren", False),
    "order": Name("Understand an order from Clipper", "Einen Auftrag von Clipper verstehen", False),
    "precheck": Name("Check an agent's draft", "Den Entwurf eines Agenten prüfen", False),
    "second_look": Name("A second look at a result", "Zweiter Blick auf ein Ergebnis", False),
    "revise": Name("Revise a text", "Einen Text überarbeiten", False),
    "edit": Name("Edit a text", "Einen Text bearbeiten", False),
    "overview": Name("Write an overview of a case", "Die Übersicht einer Akte schreiben", False),
    "screen_look": Name("Look at a window", "Ein Fenster ansehen", False),
    "theme_workshop": Name("Change a theme", "Ein Theme ändern", False),
    "sheets research": Name("Look for a sheet", "Ein Sheet suchen", False),
    "bench": Name("Measure a model", "Ein Modell messen", False),
    "probe": Name("Try a model", "Ein Modell ausprobieren", False),
    # what the hub does by itself
    "background": Name("Work in the background", "Arbeit im Hintergrund"),
    "review": Name("A second look at chat answers", "Zweiter Blick auf Chat-Antworten"),
    "topic": Name("Sort a dossier by topic", "Ein Dossier nach Thema einsortieren"),
    "place": Name("File a chat in its case", "Einen Chat in seine Akte ablegen"),
    "handover": Name("Write a handover", "Eine Übergabe schreiben"),
    "memory": Name("Take care of the memory", "Das Gedächtnis pflegen"),
    "core_review": Name("Look through the core memory", "Das Kerngedächtnis durchsehen"),
    "care": Name("Take care of the handbook", "Das Handbuch pflegen"),
    "digest_summary": Name("Take notes from chats", "Notizen aus Chats ziehen"),
    "digest_check": Name("Check the notes from chats", "Notizen aus Chats prüfen"),
    "quality": Name("Judge an answer", "Eine Antwort bewerten"),
    "embedding": Name("Prepare texts for the search", "Texte für die Suche vorbereiten"),
    # what the machines do before a model answers, for no work the hub can name
    "load": Name("Load a model", "Ein Modell laden"),
    "waking": Name("Wake a machine", "Einen Rechner wecken"),
    # what a node runs on its own (node_work.py)
    "benchmark": Name("Measure models on the node", "Modelle auf dem Node messen", False),
    "download": Name("Download a model", "Ein Modell herunterladen", False),
    "transfer": Name("Copy a model between nodes", "Ein Modell zwischen Nodes kopieren", False),
    "foreign": Name("Work for somebody else", "Arbeit für eine andere Person"),
}  # fmt: skip

_UNKNOWN = {"en": "Unknown work ({label})", "de": "Unbekannte Arbeit ({label})"}
_CHAT = {
    "en": {
        "answer": "Answer in the chat {title}",
        "after": "Look over the answer in the chat {title}",
        "check": "Look something up for the chat {title}",
        "untitled": "A new chat",
    },
    "de": {
        "answer": "Antwort im Chat {title}",
        "after": "Nacharbeit zur Antwort im Chat {title}",
        "check": "Für den Chat {title} nachsehen",
        "untitled": "Ein neuer Chat",
    },
}


def of(label: str, lang: str) -> str:
    """The sentence for a label; one without a name is said to be unknown, never left out."""
    name = NAMES.get(label)
    if name is None:
        return _UNKNOWN[lang].format(label=label)
    return name.de if lang == "de" else name.en


def background(label: str) -> bool:
    name = NAMES.get(label)
    return name is None or name.background


def in_chat(what: str, title: str, lang: str) -> str:
    """``what``: ``answer`` | ``after`` (the reader has it, the hub goes on) | ``check``."""
    from topcoat_hub.overview_titles import clip, quote

    say = _CHAT[lang]
    return clip(say[what].format(title=quote(title or say["untitled"], lang)))
