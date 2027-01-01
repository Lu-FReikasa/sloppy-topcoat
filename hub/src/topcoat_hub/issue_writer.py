"""An issue filed from the chat, written by the model before it is stored (2027-01-01, the
maintainer: the agent should understand the problem and word it, not a script copy it), and the
pictures of the message kept with it. The person's own words always stay in the issue."""

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select

from topcoat_hub import prompt_filter
from topcoat_hub.memory import parse_json_object
from topcoat_hub.models import ChatImage, ReportImage

log = logging.getLogger("topcoat_hub.chat")

MAX_TITLE = 90
MAX_DESCRIPTION = 1500
TOKENS = 500

PROMPT = (
    "Write up an issue from what the person said in the chat, for whoever fixes it later. "
    "Answer in the person's language. title: one line that names the fault, not the request "
    "to file it. description: what happens, what should happen instead, and where, in a few "
    "plain sentences. Use only what the person wrote; add no cause, file or detail of your own. "
    "You cannot see attached images."
)

SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "description": {"type": "string"}},
    "required": ["title", "description"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Written:
    title: str
    description: str


async def write(gateway: Any, model: str, text: str) -> Written | None:
    """The model's title and description of ``text``; ``None`` when it gives none (the issue is
    then filed with the person's words alone)."""
    payload: dict[str, Any] = {
        "stream": False,
        "temperature": 0,
        "max_tokens": TOKENS,
        "messages": [
            {"role": "system", "content": PROMPT},
            {"role": "user", "content": text},
        ],
        "chat_template_kwargs": {"enable_thinking": False},
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "issue", "schema": SCHEMA},
        },
    }
    try:
        data = await gateway.call(model, "/v1/chat/completions", payload, label="issue")
        parsed = parse_json_object(data["choices"][0]["message"]["content"]) or {}
        title = " ".join(str(parsed.get("title") or "").split())[:MAX_TITLE].rstrip(" .")
        description = str(parsed.get("description") or "").strip()[:MAX_DESCRIPTION]
    except Exception as exc:  # no wording is no failure: the issue is filed all the same
        log.info("issue: not written by the model (%s)", exc)
        return None
    if not title or not description or prompt_filter.holds_hidden(f"{title}\n{description}"):
        return None
    return Written(title, description)


async def keep_images(sessionmaker: Any, user_id: uuid.UUID, message_id: int) -> list[str]:
    """Copy the images of the person's chat message to where the project view shows pictures
    from (it outlives the conversation); the Markdown lines that show them."""
    lines: list[str] = []
    async with sessionmaker() as db:
        images = await db.scalars(
            select(ChatImage)
            .where(ChatImage.user_id == user_id, ChatImage.message_id == message_id)
            .order_by(ChatImage.created_at, ChatImage.id)
        )
        for image in list(images):
            kept = ReportImage(
                user_id=user_id,
                content_type=image.content_type,
                data=image.data,
                image_url=f"chat:{image.id}",
                caption="Bild aus dem Chat",
            )
            db.add(kept)
            await db.flush()
            lines.append(f"![Bild aus dem Chat](/api/reports/images/{kept.id})")
        await db.commit()
    return lines
