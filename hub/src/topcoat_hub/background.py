"""The work the hub does on its own (ARCHITECTURE D75): when each service runs and what it does.

Every background service of the hub — the two looks at a finished chat and the Nachlese, the
tidy-up of the memory, the care run, continuing stuck tasks, re-reading the knowledge base — has a
task here: a trigger (when it runs) and one step per part of the work (whether it is done, how
much in one go). The values come from the hub's settings (``TOPCOAT_*``); a service
whose interval is 0 is not started at all. (Until the flows were taken out an admin could copy a
background flow and change its values; none was ever in use.)"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from topcoat_hub.config import Settings


@dataclass(frozen=True)
class Step:
    on: bool = True
    limit: int = 0  # 0 = the hub's own number


@dataclass(frozen=True)
class Background:
    """What the settings say for one task."""

    task: str
    on: bool = True
    idle_minutes: float = 0.0
    every_hours: float = 0.0
    hour: int = -1
    event: str = ""
    steps: dict[str, Step] = field(default_factory=dict)

    def step(self, key: str) -> Step:
        return self.steps.get(key, Step())

    def limit(self, key: str, default: int) -> int:
        n = self.step(key).limit
        return n if n > 0 else default


@dataclass(frozen=True)
class StepSpec:
    key: str
    defaults: Callable[[Settings], dict[str, Any]] = lambda s: {}


@dataclass(frozen=True)
class TaskSpec:
    key: str
    trigger: Callable[[Settings], dict[str, Any]]
    steps: tuple[StepSpec, ...]


TASKS: dict[str, TaskSpec] = {
    t.key: t
    for t in (
        # A chat ends
        TaskSpec(
            "chat_end",
            lambda s: {
                "on": s.chat_digest_enabled,
                "idle_minutes": s.chat_digest_idle_seconds / 60,
                "event": "a chat has rested",
            },
            (
                StepSpec("summary"),
                StepSpec("check"),
                StepSpec("learn", lambda s: {"limit": s.chat_digest_max_learned}),
                StepSpec(
                    "review",
                    lambda s: {
                        "on": s.review_enabled,
                        "limit": s.review_batch,
                    },
                ),
            ),
        ),
        # Tidying the memory
        TaskSpec(
            "consolidation",
            lambda s: {
                "on": True,
                "every_hours": s.memory_consolidation_interval_seconds / 3600,
                "event": "the hub is idle",
            },
            (StepSpec("merge"),),
        ),
        # The care run
        TaskSpec(
            "care",
            lambda s: {
                "on": True,
                "hour": s.memory_care_hour,
                "every_hours": s.memory_care_idle_every_hours,
                "event": "the night hour, or the hub is idle",
            },
            (
                StepSpec("device_pass"),
                StepSpec("expire"),
                StepSpec("archive"),
                StepSpec("confirm"),
                StepSpec("core_review"),
                StepSpec("crosscheck"),
            ),
        ),
        # The lab digest
        TaskSpec(
            "lab_digest",
            lambda s: {
                "on": s.lab_digest_enabled,
                "hour": s.lab_digest_hour,
                "every_hours": s.lab_digest_idle_every_hours,
                "event": "the night hour, or the hub is idle",
            },
            (
                StepSpec("collect"),
                StepSpec("rules"),
                StepSpec("notify"),
            ),
        ),
        # Continue stuck tasks
        TaskSpec(
            "resume",
            lambda s: {"on": s.resume_stuck_enabled, "event": "a node comes online"},
            (StepSpec("resume", lambda s: {"limit": s.resume_stuck_max}),),
        ),
        # Re-read the knowledge base
        TaskSpec(
            "knowledge",
            lambda s: {
                "on": True,
                "every_hours": s.knowledge_reindex_seconds / 3600,
                "event": "the interval has passed",
            },
            (
                StepSpec("reindex"),
                StepSpec("project_reports"),
                StepSpec("dossier_topics"),
            ),
        ),
        # Project reminders
        TaskSpec(
            "project_reminders",
            lambda s: {
                "on": True,
                "every_hours": s.project_reminder_tick_seconds / 3600,
                "event": "the minute is up",
            },
            (
                StepSpec("fire", lambda s: {"limit": s.project_reminder_catchup_hours}),
                StepSpec("digest", lambda s: {"on": s.project_digest_enabled}),
            ),
        ),
    )
}


def defaults(task: str, settings: Settings) -> Background:
    """What the hub's settings say for the task."""
    spec = TASKS[task]
    trig = {"on": True, "idle_minutes": 0.0, "every_hours": 0.0, "hour": -1, "event": ""}
    trig.update(spec.trigger(settings))
    steps = {}
    for st in spec.steps:
        values = {"on": True, "limit": 0, **st.defaults(settings)}
        steps[st.key] = Step(bool(values["on"]), int(values["limit"]))
    return Background(
        task=task,
        on=bool(trig["on"]),
        idle_minutes=float(trig["idle_minutes"]),
        every_hours=float(trig["every_hours"]),
        hour=int(trig["hour"]),
        event=str(trig["event"]),
        steps=steps,
    )


def current(service: Any, task: str, settings: Settings | None = None) -> Background:
    """What a service is to do now: what the settings say for its task."""
    return defaults(task, settings or service.settings)
