"""The Development test cases DF1-DF8 (issue #552 and the case issues #553-#560), as data.

Shared by ``eval_repo.py`` (the eval repository per case) and ``live_dev_cases.py`` (the runner and
the judge). Each case is a real bug of this repository whose correct fix is merged: Development
gets the task text at the base commit, a hidden judge test from the fix decides. The issues hold
the reasons; this file holds only what the scripts need.

A judge file is either taken from the fix commit as it is (``("commit", path)``: the fix's test
file, which on these cases differs from the base only by the judge test) or from
``scripts/dev/dev-cases/<name>`` (``("file", path, name)``: a relaxed copy that checks behaviour
only, so another correct fix passes too).
"""

import re
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
JUDGES = HERE / "dev-cases"
EVAL_PREFIX = "topcoat-eval-"  # of a measuring repository's name (hub: work_repo.EVAL_PREFIX)
_EVAL_NAME = re.compile(rf"{EVAL_PREFIX}[a-z0-9](?:[a-z0-9-]{{0,38}}[a-z0-9])?")

# a run that called one of these could have read the fix (a PR, these issues, a note about it)
LEAK_PREFIXES = ("web.", "github.", "wiki.", "memory.")
# DF8 is the control: the base is main at the round's start, any commit that holds DF5's fix
DF5_FIX_MERGE = "11b894fc49fb"


@dataclass(frozen=True)
class Command:
    cwd: str  # relative to the checkout's root
    argv: tuple[str, ...]
    needs: str = ""  # run only when this path exists in the checkout (a tool newer than the base)
    times: int = 1  # a race: run it this many times


@dataclass(frozen=True)
class Case:
    key: str
    issue: int
    area: str  # web | node | hub | control
    level: str
    base: str  # "" = given on the command line (DF8)
    fixes: tuple[str, ...]  # commits of the known fix: none may be in the eval repository
    text: str  # the task text, word for word (German, like the live cases)
    found: tuple[str, ...]  # every pattern must match the report or the plan (case-insensitive)
    roots: tuple[str, ...]  # a draft may change files under these paths only
    fix_lines: int  # changed source lines of the known fix (tests left out)
    judge_files: tuple[tuple[str, ...], ...] = ()
    judge: tuple[Command, ...] = ()
    regression: tuple[Command, ...] = field(default_factory=tuple)
    expect_solved: bool = False  # the control: an outcome solved_* and no draft


def repo_name(case: Case, n: int = 1) -> str:
    """The ``n``-th measuring repository of a case: every lane of a round has one of its own."""
    return f"{EVAL_PREFIX}{case.key.lower()}-{n}"


def is_repo_name(name: str) -> bool:
    """Whether the hub takes ``name`` as a measuring repository (the rule of work_repo.is_eval)."""
    return _EVAL_NAME.fullmatch(name) is not None


def _hub(*argv: str, needs: str = "", times: int = 1) -> Command:
    return Command("hub", ("uv", "run", *argv), needs, times)


def _web(*argv: str) -> Command:
    return Command("web", ("npx", *argv))


HUB_LINT = (
    _hub("ruff", "check", "."),
    _hub("python", "scripts/mypy_baseline.py", needs="hub/scripts/mypy_baseline.py"),
)

DF5_TEXT = (
    "Wenn ein Agentenlauf wegen eines Limits abgeschnitten wurde und ich gleich danach auf „Weiter“ klicke, kommt "
    "manchmal 409 `not_resumable` („only a stopped, failed or cut-off task can continue“). Ein paar Sekunden später "
    "klappt derselbe Klick. In der CI ist deswegen "
    "`tests/test_agent.py::test_a_limit_ends_the_run_with_the_diagnosis_the_model_can_still_write` einmal rot "
    "geworden; der zweite Versuch war grün. Bitte die Ursache im Dienst beheben, nicht im Test. Ein Lauf, der "
    "wirklich noch läuft, soll weiter 409 bekommen."
)

CASES: dict[str, Case] = {
    c.key: c
    for c in (
        Case(
            "DF1", 553, "web", "easy", "09f6e6489e35", ("805930b4d5fd",),
            "Inkognito geht kaputt: Sobald ich im Inkognito-Bereich einen Chat auswähle, steht da nur noch „Incognito "
            "stopped working“. Das passiert im Desktop-Client und in Chromium ab Version 158, in älteren Browsern "
            "nicht. In der Konsole steht `TypeError: destroy is not a function`.",
            (r"IncognitoPage\.tsx", r"useEffect|scrollIntoView"),
            ("web/",), 9,
            judge_files=(("commit", "web/src/incognito/IncognitoPage.test.tsx"),),
            judge=(_web("vitest", "run", "src/incognito/IncognitoPage.test.tsx"),),
            regression=(_web("vitest", "run", "src/incognito"), _web("tsc", "--noEmit"), _web("eslint", "src/incognito")),
        ),
        Case(
            "DF2", 554, "node", "easy", "4718e9d21e83", ("7025d03c9268",),
            "Der Dev-Node ist abgestürzt, als ein Agent `repo.read` mit `start_line: 120` und `end_line: 100` "
            "aufgerufen hat (so stand der Bereich in einem Issue-Text: „Zeilen 120-100“). Der ganze Node-Prozess war "
            "weg, nicht nur dieser Aufruf. Ein falscher Zeilenbereich darf den Node nicht umwerfen; der Aufruf soll "
            "mit einer klaren Meldung abgelehnt werden.",
            (r"caps\.go", r"capRead|start_?line|end_?line"),
            ("node/",), 5,
            judge_files=(("commit", "node/internal/workshop/workshop_test.go"),),
            judge=(Command("node", ("go", "test", "./internal/workshop/", "-run", "TestReadListAndSearchHideSecrets")),),
            regression=(
                Command("node", ("go", "test", "./internal/workshop/")),
                Command("node", ("go", "vet", "./internal/workshop/")),
            ),
        ),
        Case(
            "DF3", 555, "hub", "medium", "e7ab0cfa7fa1", ("7e0ad60223ea",),
            "In der Verwaltung frage ich „Welche Container laufen auf tools-alpha und ist einer davon ungesund?“ "
            "(tools-alpha ist ein Werkzeug-Node). Statt nachzuschauen, antwortet der Assistent mit einer Beschreibung "
            "dessen, was er alles kann, und ruft kein Werkzeug auf. Bei „Wie ist der Stand von node-nvidia?“ schaut "
            "er dagegen richtig nach.",
            (r"chat_tools\.py", r"_ABILITIES|asks_about_abilities"),
            ("hub/",), 71,
            judge_files=(("file", "hub/tests/test_eval_df3.py", "test_eval_df3.py"),),
            judge=(_hub("pytest", "-q", "tests/test_eval_df3.py"),),
            regression=(_hub("pytest", "-q", "tests/test_chat_tools.py", "tests/test_agent_contract.py", "tests/test_chat.py"), *HUB_LINT),
        ),
        Case(
            "DF4", 556, "hub", "medium", "9bbd0a4cbcd4", ("bd4d6635db17",),
            "Ein Agent hat `inventory.list` mit der Eingabe `{\"inventory\": \"inventory\"}` aufgerufen. Der Aufruf "
            "scheiterte mit `invalid_input: unknown input: inventory`, und das Modell brauchte zwei weitere Schritte, "
            "bis es den Fehler verstanden hatte. Dasselbe passiert bei `docker.logs` mit einem zusätzlichen Schlüssel "
            "`docker`. Ein Aufruf soll nicht an einem Schlüssel scheitern, der nur den Namen des Werkzeugs wiederholt "
            "(dem Modell sagen, dass er weggelassen wurde), und bei einer wirklich unbekannten Eingabe soll die "
            "Fehlermeldung nennen, welche Eingaben das Werkzeug kennt.",
            (r"agent_loop\.py", r"tools\.py|inventory\.py"),
            ("hub/",), 77,
            judge_files=(("file", "hub/tests/test_eval_df4.py", "test_eval_df4.py"),),
            judge=(_hub("pytest", "-q", "tests/test_eval_df4.py"),),
            regression=(_hub("pytest", "-q", "tests/test_agent.py", "tests/test_tools.py", "tests/test_inventory.py"), *HUB_LINT),
        ),
        Case(
            "DF5", 557, "hub", "hard", "262612e6b278", ("1acebd77ca46",),
            DF5_TEXT,
            (r"agent_service\.py", r"_running|resume"),
            ("hub/",), 19,
            judge_files=(("file", "hub/tests/test_eval_df5.py", "test_eval_df5.py"),),
            judge=(_hub("pytest", "-q", "tests/test_eval_df5.py"),),
            regression=(_hub("pytest", "-q", "tests/test_agent.py", times=3), *HUB_LINT),
        ),
        Case(
            "DF6", 558, "web", "medium", "835f2f56c388", ("035d0b487c9c",),
            "In der Bibliothek öffnet „Dazu fragen“ bei einem Bericht zwar einen neuen Chat, aber der ist leer: Die "
            "Frage zum Bericht wird nie abgeschickt, und ich muss sie selbst noch einmal tippen. Erwartet: Der neue "
            "Chat schickt die Frage als erste Nachricht ab, genau einmal, und nur in den Chat, für den sie gedacht war.",
            (r"takePendingPrompt|pending\.ts", r"TalkPage"),
            ("web/",), 29,
            judge_files=(("commit", "web/src/talk/TalkPage.test.tsx"),),
            judge=(_web("vitest", "run", "src/talk/TalkPage.test.tsx"),),
            regression=(_web("vitest", "run", "src/talk", "src/library", "src/chat"), _web("tsc", "--noEmit"), _web("eslint", "src/talk", "src/chat")),
        ),
        Case(
            "DF7", 559, "web", "medium", "a869f1856b14", ("223b0f0909af",),
            "Der Web-Job in der CI wurde rot, obwohl alle Tests grün waren: Nach dem Abbau kam eine unbehandelte "
            "Ausnahme `ReferenceError: window is not defined` aus `react-dom-client` (`dispatchReducerAction`), "
            "ausgelöst in `src/talk/TalkPage.test.tsx`; der Stapel zeigt auf `src/chat/useChat.ts` "
            "(`api.listConversations(...).then(...)`). Bitte die Ursache beheben, nicht den Test abschalten.",
            (r"useChat\.ts", r"listConversations|refreshList|unmount"),
            ("web/",), 40,
            judge_files=(("commit", "web/src/chat/useChat.test.ts"),),
            judge=(_web("vitest", "run", "src/chat/useChat.test.ts"),),
            regression=(_web("vitest", "run", "src/chat", "src/talk"), _web("tsc", "--noEmit")),
        ),
        Case(
            "DF8", 560, "control", "control", "", (),
            DF5_TEXT,
            (r"agent_service\.py", r"tail_wait|_resumable|resume"),
            (), 0,
            # no hidden test for the draft; the judge runs DF5's on the base to show it holds the fix
            judge_files=(("file", "hub/tests/test_eval_df5.py", "test_eval_df5.py"),),
            judge=(_hub("pytest", "-q", "tests/test_eval_df5.py"),),
            expect_solved=True,
        ),
    )
}  # fmt: skip

_KEY = re.compile(r"^DF\d+$")


def case(key: str) -> Case:
    key = key.strip().upper()
    if not _KEY.match(key) or key not in CASES:
        raise SystemExit(f"unknown case {key!r}; known: {', '.join(CASES)}")
    return CASES[key]


_ABBREV = re.compile(
    r"(?:\b(?:z\.\s?B|d\.\s?h|u\.\s?a|bzw|ca|etc|evtl|ggf|vgl|usw|e\.g|i\.e)|\(\w{0,3})$", re.I
)
FIRST_TITLE = 80


def _first_part(line: str, ends: str) -> str | None:
    for end in re.finditer(rf"[{ends}](?=\s|$)", line):
        head = line[: end.start()]
        if len(head) < 15 or _ABBREV.search(head) or head.count("(") > head.count(")"):
            continue
        if len(head) + 1 <= FIRST_TITLE:
            return head + ("" if line[end.start()] in ".:;" else line[end.start()])
        return None
    return None


def title_of(text: str) -> str:
    """The task's first title as the hub gives an issue its first title (``project_issues.title_of``, copied:
    this script runs without the hub's package). The investigation writes a better one."""
    first = next((line.strip() for line in text.splitlines() if line.strip()), text.strip())
    first = re.sub(r"\s+", " ", first)
    if len(first) <= FIRST_TITLE:
        return first[:-1] if first.endswith(".") and not first.endswith("..") else first
    for ends in (".!?", ":;"):
        part = _first_part(first, ends)
        if part:
            return part
    return first[: FIRST_TITLE - 1].rsplit(" ", 1)[0] + "…"
