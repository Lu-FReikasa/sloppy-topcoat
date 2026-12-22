"""What a task was asked, without the hub's own words around it, for the titles a person reads.

The prompt of a task often starts with a header the hub wrote (``[request from assistant in the
project ...]``), with the goal line of a check (``Ziel: ...``) or with a note of the hub to the chat
(``[Message from the hub, not from the user] ...``). A result was named after that first line. Only
the forms the hub writes itself are taken off; a title a person began with a bracket stays."""

import re

# the header of a request or an order (message_service.request_prompt): ids to the first blank line
_REQUEST = re.compile(r"^\[(?:request|order) from \S+ in the project (?P<name>.*)$")
# the headers that name a task or a project; what follows them is written for the model
_NAMED = re.compile(
    r"^\[(?:project task: |project [0-9a-f]{8}-[0-9a-f-]{27}: "
    r"|review of a message in the project |(?:sorting|planner) run for the project )(?P<name>.*)$"
)
_HUB_NOTE = re.compile(r"^\[(?:Message from the hub|Nachricht vom Hub)\b[^\]\n]*(?:\]\s*|…?$)")
# the hub's note names the research it is about (research_chat.SUMMARY_NOTE)
_ABOUT = re.compile(r"[„“\"](?P<name>.+?)[“”\"] (?:is|ist)\b")
_RETRY = re.compile(r"^\[retry\]\s*")
_GOAL = re.compile(r"^(?:Ziel|Goal): *(?=\S)")
_FRAME = re.compile(r"^(?:depth|revise): .*(?:\n|$)")
# the first line of an order's text (messages.body_of): the branch, not what is asked
_ORDER = re.compile(r"^\S+ on \S+, branch \S+\s*\n\s*\n")
_LAYERS = 6  # headers inside each other: a request whose topic is a note of the hub


def _name(match: re.Match[str]) -> str:
    return match["name"].strip().removesuffix("…").strip().removesuffix("]").strip()


def is_internal(title: str) -> bool:
    """Whether a stored title is the hub's own wording."""
    line = title.strip()
    return any(p.match(line) for p in (_REQUEST, _NAMED, _HUB_NOTE, _RETRY, _GOAL))


def is_request(prompt: str) -> bool:
    """Whether a task was started for a request or an order of an Akte
    (``message_service.request_prompt``)."""
    return bool(_REQUEST.match(prompt.lstrip().partition("\n")[0]))


def asked(text: str) -> str:
    """The text without the hub's words around it; empty when nothing else is in it."""
    text = text.strip()
    for _ in range(_LAYERS):
        before = text
        text = _FRAME.sub("", text, count=1).lstrip()
        text = _RETRY.sub("", _GOAL.sub("", text))
        first, _, rest = text.partition("\n")
        if m := _REQUEST.match(first):
            body = _ORDER.sub("", rest.partition("\n\n")[2].strip() + "\n")
            text = body.strip() or _name(m)
        elif m := _NAMED.match(first):
            text = _name(m)
        elif m := _HUB_NOTE.match(first):
            about = _ABOUT.search(first)
            text = about["name"] if about else text[m.end() :].strip()
        if text == before:
            break
    return text


def shown(title: str, source: str = "") -> str:
    """The title of a result as a person reads it: a stored title in the hub's wording is made
    again from ``source`` (the prompt or the question), any other stays as it is."""
    if not is_internal(title):
        return title
    for text in (source, title):
        line = " ".join(next(iter(asked(text).splitlines()), "").split())
        if line and not is_internal(line):
            return line[:200]
    return title
