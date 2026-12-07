"""The base of the hub's typed API answers (tech debt review 2, finding 04).

A route names its answer with ``response_model=`` and keeps returning the dict it built before;
FastAPI checks that dict against the model on the way out. ``extra="forbid"`` makes a key the
handler returns but the model does not name fail the hub tests, instead of vanishing from the
answer without a sound. JSON columns of stored rows (sources, stats, a question's context) stay
loose maps in the models: an old row of another shape must never turn an answer into an error.
"""

from pydantic import BaseModel, ConfigDict
from starlette.responses import StreamingResponse


class Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Started(Answer):
    """A background run was started (202)."""

    started: bool


class EventStream(StreamingResponse):
    """Server-sent events, not JSON: as a route's ``response_class`` the OpenAPI document says so
    instead of an empty JSON body (the handler still returns its own response)."""

    media_type = "text/event-stream"
