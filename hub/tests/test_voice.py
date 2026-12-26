"""The voice path (D127, issue #55): the WebSocket from a client to the node's voice services."""

import asyncio
import base64
import contextlib
import json
import struct
import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from starlette.websockets import WebSocketDisconnect

from tests.conftest import AUTH, DEV_TOKEN, TEST_DB_URL
from tests.fakenode import FakeNode, eventually, pair, tools_inventory
from tests.users import make_user
from topcoat_hub.voice import MAX_PCM_BYTES, only_words, pieces, speakable, wav, word_list
from topcoat_hub.voice_pronunciation import respell

WAV_OUT = b"RIFF-fake-wav"
VOICE_CAPS = [
    {
        "name": "voice.transcribe",
        "description": "speech to text (test)",
        "read_only": True,
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["audio_base64"],
            "properties": {
                "audio_base64": {"type": "string", "minLength": 1, "maxLength": 3400000},
                "model": {"type": "string"},
                "language": {"type": "string", "pattern": "^(auto|[a-z]{2,3})$"},
            },
        },
    },
    {
        "name": "voice.speak",
        "description": "text to speech (test)",
        "read_only": True,
        "input_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["text"],
            "properties": {
                "text": {"type": "string", "minLength": 1, "maxLength": 600},
                "voice": {"type": "string"},
            },
        },
    },
]


DIALOGUE_CAP = {
    "name": "voice.dialogue",
    "description": "live dialogue with a full-duplex speech model (test)",
    "read_only": True,
    "input_schema": {"type": "object"},
}


def voice_node(
    client: TestClient,
    connect: Any,
    transcript: str = "wie spät ist es",
    dialogue: bool = False,
    caps: list[dict[str, Any]] | None = None,
    voice: dict[str, Any] | None = None,
) -> FakeNode:
    node_id, key = pair(client, "node-voice", role="tools")
    node = connect(node_id, key)
    inv = tools_inventory()
    inv["capabilities"] += (caps or VOICE_CAPS) + ([DIALOGUE_CAP] if dialogue else [])
    wired = {"name": "eth0", "mac": "02:00:00:00:00:07", "kind": "ethernet"}
    inv.setdefault("hardware", {})["network"] = [wired]  # the hub can wake it
    if voice is not None:
        inv["voice"] = voice
    node.inventory = inv
    node.capability_answers["voice.transcribe"] = {"text": f" {transcript} ", "language": "de"}

    def speak(args: dict[str, Any]) -> dict[str, Any]:
        if args.get("voice") in ("missing-voice", "pokka-missing"):
            return {"error": {"code": "capability_failed", "message": "no such voice"}}
        return {"audio_base64": base64.b64encode(WAV_OUT).decode(), "format": "wav"}

    node.capability_answers["voice.speak"] = speak
    node.handshake()
    node.serve()
    cfg = client.get(f"/api/nodes/{node_id}", headers=AUTH).json()["config"]
    extra = ["voice.dialogue"] if dialogue else []
    cfg["capabilities"] = [*cfg["capabilities"], "voice.transcribe", "voice.speak", *extra]
    assert client.put(f"/api/nodes/{node_id}/config", headers=AUTH, json=cfg).status_code == 200

    def stored() -> None:
        usable = client.get(f"/api/nodes/{node_id}/capabilities", headers=AUTH).json()["usable"]
        assert "voice.speak" in usable

    eventually(stored)
    node.node_id = node_id  # type: ignore[attr-defined]
    node.pair_key = key  # type: ignore[attr-defined]
    return node


@contextlib.contextmanager
def opened(client: TestClient, token: str = DEV_TOKEN) -> Iterator[Any]:
    with client.websocket_connect("/api/voice/ws") as ws:
        ws.send_text(json.dumps({"type": "auth", "token": token}))
        yield ws


def audit_rows() -> list[dict[str, Any]]:
    engine = create_engine(TEST_DB_URL)
    with engine.connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                text(
                    "SELECT capability, ok, input, output_excerpt FROM tool_calls "
                    "WHERE capability LIKE 'voice.%' ORDER BY id"
                )
            ).mappings()
        ]
    engine.dispose()
    return rows


# --- the pure parts ---------------------------------------------------------------------------


def test_the_wav_header_says_mono_16_bit_at_the_rate() -> None:
    out = wav(b"\x01\x00\x02\x00\x03", 16000)  # half a sample at the end is dropped
    assert out[:4] == b"RIFF" and out[8:16] == b"WAVEfmt "
    channels, rate = struct.unpack("<HI", out[22:28])
    assert (channels, rate) == (1, 16000)
    assert struct.unpack("<I", out[40:44])[0] == 4 and len(out) == 48


def test_an_answer_is_spoken_sentence_by_sentence_without_its_markdown() -> None:
    answer = (
        "**Ja**, der Container läuft. Siehe [die Liste](https://x.example/a).\n\n"
        "```\ndocker ps\n```\n- `web` ist oben!"
    )
    assert pieces(answer) == ["Ja, der Container läuft.", "Siehe die Liste.", "web ist oben!"]
    assert speakable("## Titel") == "Titel"


def test_a_long_sentence_is_cut_below_the_node_limit() -> None:
    long = ", ".join(["ein Wort mehr"] * 80) + "."
    out = pieces(long)
    assert len(out) > 1 and all(len(p) <= 600 for p in out)
    assert " ".join(out).replace(" ", "") == long.replace(" ", "")


def test_computing_words_are_respelled_for_a_german_voice_only() -> None:
    written = "Das Backup, die Logs und der Backup-Server: 2 Terabyte."
    said = "Das Bäckapp, die Loggs und der Bäckapp-Server: 2 Terabait."
    assert respell(written) == respell(written, "de_DE-thorsten-medium") == said
    assert respell(written, "en_US-lessac-medium") == written
    assert respell(written, "pokka-de") == respell(written, "tinyvoca-f01") == written


def test_only_whole_written_words_are_respelled() -> None:
    for written in (
        "Der Container und das Update laufen.",  # espeak reads them well
        "Er log mich an.",
        "Der Backupplan liegt in /srv/Backup/heute und Backup.sh.",
    ):
        assert respell(written) == written


# --- the socket -------------------------------------------------------------------------------


def test_without_a_token_the_socket_closes(client: TestClient) -> None:
    with client.websocket_connect("/api/voice/ws") as ws:
        ws.send_text(json.dumps({"type": "auth", "token": "wrong"}))
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 4401


@pytest.mark.parametrize("token", ["töken", "\ud800", "tc_\ud800"])
def test_a_token_of_odd_text_closes_the_socket_as_a_wrong_one(
    client: TestClient, token: str
) -> None:
    with client.websocket_connect("/api/voice/ws") as ws:
        ws.send_text(json.dumps({"type": "auth", "token": token}))
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 4401


def _auth_frame(size: int) -> str:
    """A sign-in frame with the right token, padded to ``size`` characters."""
    frame = json.dumps({"type": "auth", "token": DEV_TOKEN, "pad": ""})
    return frame.replace('"pad": ""', '"pad": "' + "x" * (size - len(frame)) + '"')


def test_a_sign_in_frame_of_a_few_kilobytes_is_read(client: TestClient) -> None:
    with client.websocket_connect("/api/voice/ws") as ws:
        ws.send_text(_auth_frame(4000))
        assert ws.receive_json()["type"] == "ready"


def test_an_oversized_first_frame_closes_the_socket_even_with_a_valid_token(
    client: TestClient,
) -> None:
    with client.websocket_connect("/api/voice/ws") as ws:
        ws.send_text(_auth_frame(5000))
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 1009


def test_the_sign_in_limit_is_4_kib_exactly(client: TestClient) -> None:
    with client.websocket_connect("/api/voice/ws") as ws:
        ws.send_text(_auth_frame(4096))
        assert ws.receive_json()["type"] == "ready"
    with client.websocket_connect("/api/voice/ws") as ws:
        ws.send_text(_auth_frame(4097))
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 1009


def test_the_sign_in_limit_counts_bytes_not_characters(client: TestClient) -> None:
    frame = _auth_frame(3000).replace("x" * 1500, "\u00e9" * 1500)  # 1500 two-byte characters
    assert len(frame) < 4096 < len(frame.encode())
    with client.websocket_connect("/api/voice/ws") as ws:
        ws.send_text(frame)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 1009


def test_a_binary_first_frame_signs_nobody_in(client: TestClient) -> None:
    with client.websocket_connect("/api/voice/ws") as ws:
        ws.send_bytes(json.dumps({"type": "auth", "token": DEV_TOKEN}).encode())
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 4401


def test_a_client_that_never_signs_in_is_closed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("topcoat_hub.api.voice.AUTH_TIMEOUT", 0.2)
    with (
        client.websocket_connect("/api/voice/ws") as ws,
        pytest.raises(WebSocketDisconnect) as closed,
    ):
        ws.receive_text()
    assert closed.value.code == 4401


def test_the_status_says_whether_a_node_can_listen_and_speak(
    client: TestClient, connect: Any
) -> None:
    assert client.get("/api/voice", headers=AUTH).json() == {
        "transcribe": False,
        "speak": False,
        "dialogue": False,
        "asleep": None,
    }
    voice_node(client, connect)
    assert client.get("/api/voice", headers=AUTH).json() == {
        "transcribe": True,
        "speak": True,
        "dialogue": False,
        "asleep": None,
    }
    assert client.get("/api/voice").status_code == 401


def test_without_a_voice_node_ready_says_so_and_listening_fails_softly(
    client: TestClient,
) -> None:
    with opened(client) as ws:
        assert ws.receive_json() == {
            "type": "ready",
            "transcribe": False,
            "speak": False,
            "dialogue": False,
        }
        ws.send_text(json.dumps({"type": "listen", "id": "u1", "rate": 16000}))
        ws.send_bytes(b"\x00\x01" * 800)
        ws.send_text(json.dumps({"type": "end", "id": "u1"}))
        msg = ws.receive_json()
        assert msg["type"] == "error" and msg["id"] == "u1" and msg["code"] == "no_voice_node"


def test_a_recording_becomes_its_transcript_and_nothing_of_it_is_kept(
    client: TestClient, connect: Any
) -> None:
    node = voice_node(client, connect)
    with opened(client) as ws:
        assert ws.receive_json() == {
            "type": "ready",
            "transcribe": True,
            "speak": True,
            "dialogue": False,
        }
        ws.send_text(json.dumps({"type": "listen", "id": "u1", "rate": 16000, "language": "de"}))
        for _ in range(3):
            ws.send_bytes(b"\x10\x00" * 1600)
        ws.send_text(json.dumps({"type": "end", "id": "u1"}))
        assert ws.receive_json() == {
            "type": "transcript",
            "id": "u1",
            "text": "wie spät ist es",
            "language": "de",
        }
    call = node.capability_calls[-1]
    assert call["capability"] == "voice.transcribe" and call["input"]["language"] == "de"
    assert "words" not in call["input"]  # a node that does not know the field would refuse it
    sent = base64.b64decode(call["input"]["audio_base64"])
    assert sent[:4] == b"RIFF" and len(sent) == 44 + 3 * 3200
    # audited without the audio and without what was said (D127)
    [row] = audit_rows()
    assert row["capability"] == "voice.transcribe" and row["ok"] is True
    assert "audio_base64" not in json.dumps(row["input"]) and row["output_excerpt"] is None
    # the hub wrote no message: the client posts the transcript through the chat
    engine = create_engine(TEST_DB_URL)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM messages")).scalar() == 0
    engine.dispose()


def test_an_incognito_recording_and_answer_are_audited_without_content(
    client: TestClient, connect: Any
) -> None:
    """``incognito`` is the client's word: it never skips the audit, and the row holds nothing of
    what was said either way."""
    voice_node(client, connect)
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "listen", "id": "u1", "incognito": True}))
        ws.send_bytes(b"\x10\x00" * 100)
        ws.send_text(json.dumps({"type": "end", "id": "u1"}))
        assert ws.receive_json()["type"] == "transcript"
        ws.send_text(json.dumps({"type": "speak", "id": "s1", "text": "Hallo.", "incognito": True}))
        assert ws.receive_json()["type"] == "audio"
        ws.receive_bytes()
        assert ws.receive_json()["type"] == "spoken"
    rows = audit_rows()
    assert [r["capability"] for r in rows] == ["voice.transcribe", "voice.speak"]
    for r in rows:
        assert set(r["input"]) == {"withheld"} and r["output_excerpt"] is None
    assert "Hallo" not in json.dumps(rows) and "spät" not in json.dumps(rows)


def test_a_refused_private_call_keeps_no_word_of_what_was_said(
    client: TestClient, connect: Any
) -> None:
    """The schema's message and the node's error can quote the input: a voice call's audit row
    keeps neither, while the person still gets the full reason."""
    caps = json.loads(json.dumps(VOICE_CAPS))
    caps[1]["input_schema"]["properties"]["text"]["maxLength"] = 8
    node = voice_node(client, connect, caps=caps)
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "speak", "id": "s1", "text": "Geheimnis Nummer eins."}))
        refused = ws.receive_json()
        assert refused["type"] == "error" and refused["code"] == "invalid_input"
        assert "Geheimnis" in refused["message"]
    node.capability_answers["voice.speak"] = lambda args: {
        "error": {"code": "capability_failed", "message": f"cannot say {args['text']!r}"}
    }
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "speak", "id": "s2", "text": "Kuchen."}))
        assert ws.receive_json()["code"] == "capability_failed"
    engine = create_engine(TEST_DB_URL)
    with engine.connect() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                text("SELECT code, error, input FROM tool_calls WHERE capability = 'voice.speak'")
            ).mappings()
        ]
    engine.dispose()
    assert [r["code"] for r in rows] == ["invalid_input", "capability_failed"]
    assert "maxLength" in rows[0]["error"]
    kept = json.dumps(rows)
    assert "Geheimnis" not in kept and "Kuchen" not in kept


def test_a_recording_over_the_limit_is_refused(client: TestClient, connect: Any) -> None:
    node = voice_node(client, connect)
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "listen", "id": "u1"}))
        chunk = b"\x00" * 500_000
        for _ in range(MAX_PCM_BYTES // len(chunk) + 1):
            ws.send_bytes(chunk)
        ws.send_text(json.dumps({"type": "end", "id": "u1"}))
        assert ws.receive_json()["code"] == "too_long"
    assert not any(c["capability"] == "voice.transcribe" for c in node.capability_calls)


def test_only_a_few_recordings_are_read_at_once(client: TestClient, connect: Any) -> None:
    node = voice_node(client, connect)
    gate = threading.Event()
    answer: dict[str, Any] = node.capability_answers["voice.transcribe"]

    def slow(args: dict[str, Any]) -> dict[str, Any]:
        gate.wait(5)
        return answer

    node.capability_answers["voice.transcribe"] = slow
    with opened(client) as ws:
        ws.receive_json()
        for n in range(3):  # two are read, the third waits for none of them
            ws.send_text(json.dumps({"type": "listen", "id": f"u{n}"}))
            ws.send_bytes(b"\x10\x00" * 100)
            ws.send_text(json.dumps({"type": "end", "id": f"u{n}"}))
        refused = ws.receive_json()
        assert (refused["id"], refused["code"]) == ("u2", "busy")
        gate.set()
        assert {ws.receive_json()["id"] for _ in range(2)} == {"u0", "u1"}


def test_an_answer_comes_back_as_audio_pieces_in_order(client: TestClient, connect: Any) -> None:
    node = voice_node(client, connect)
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "speak", "id": "s1", "text": "Erstens. Zweitens!"}))
        ws.send_text(json.dumps({"type": "speak", "id": "s2", "text": "Drittens?"}))
        got = []
        while len(got) < 5:
            msg = ws.receive_json()
            if msg["type"] == "audio":
                assert ws.receive_bytes() == WAV_OUT and msg["bytes"] == len(WAV_OUT)
                got.append((msg["id"], msg["seq"], msg["text"]))
            else:
                got.append((msg["type"], msg["id"]))
        assert got == [
            ("s1", 0, "Erstens."),
            ("s1", 1, "Zweitens!"),
            ("spoken", "s1"),
            ("s2", 0, "Drittens?"),
            ("spoken", "s2"),
        ]
    assert [c["input"] for c in node.capability_calls if c["capability"] == "voice.speak"] == [
        {"text": "Erstens."},
        {"text": "Zweitens!"},
        {"text": "Drittens?"},
    ]


def test_the_pronunciation_aid_changes_what_is_spoken_never_what_is_shown(
    client: TestClient, connect: Any
) -> None:
    node = voice_node(client, connect)
    said = "Das Backup ist fertig."

    def shown() -> list[str]:
        with opened(client) as ws:
            ws.receive_json()
            ws.send_text(json.dumps({"type": "speak", "id": "s1", "text": said}))
            texts = []
            while (msg := ws.receive_json())["type"] == "audio":
                ws.receive_bytes()
                texts.append(msg["text"])
        return texts

    assert shown() == [said]  # off by default
    body = {"value": True}
    url = "/api/admin/params/voice_pronunciation"
    assert client.put(url, headers=AUTH, json=body).status_code == 200
    assert shown() == [said]
    assert [
        c["input"]["text"] for c in node.capability_calls if c["capability"] == "voice.speak"
    ] == [said, "Das Bäckapp ist fertig."]


def test_cancel_stops_the_speech_that_waits(client: TestClient, connect: Any) -> None:
    node = voice_node(client, connect)
    gate = threading.Event()
    fast = node.capability_answers["voice.speak"]

    def slow(args: dict[str, Any]) -> dict[str, Any]:
        gate.wait(5)
        return fast(args)

    node.capability_answers["voice.speak"] = slow
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "speak", "id": "s1", "text": "Eins. Zwei. Drei."}))
        ws.send_text(json.dumps({"type": "speak", "id": "s2", "text": "Vier."}))
        time.sleep(0.3)  # the first piece is with the node now
        ws.send_text(json.dumps({"type": "cancel"}))  # the person speaks again (barge-in)
        cancelled = {ws.receive_json()["id"], ws.receive_json()["id"]}
        assert cancelled == {"s1", "s2"}
        gate.set()
        ws.send_text(json.dumps({"type": "ping"}))
        assert ws.receive_json() == {"type": "pong"}  # nothing of s1 or s2 came after the cancel
    spoken = [c for c in node.capability_calls if c["capability"] == "voice.speak"]
    assert len(spoken) == 1


def test_the_persona_of_the_chat_speaks_with_its_voice(client: TestClient, connect: Any) -> None:
    node = voice_node(client, connect)
    persona = client.post(
        "/api/personas",
        headers=AUTH,
        json={"name": "Sprecher", "components": {"free_text": "Du sprichst kurz."}},
    ).json()
    r = client.put(f"/api/personas/{persona['id']}", headers=AUTH, json={"voice": "de_DE-thorsten"})
    assert r.status_code == 200, r.text
    assert r.json()["defaults"]["voice"] == "de_DE-thorsten"
    assert r.json()["version"] == persona["version"]  # the text did not change
    conv = client.post(
        "/api/conversations", headers=AUTH, json={"persona_ref": persona["id"]}
    ).json()
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(
            json.dumps(
                {"type": "speak", "id": "s1", "text": "Hallo.", "conversation_id": conv["id"]}
            )
        )
        assert ws.receive_json()["type"] == "audio"
        ws.receive_bytes()
        ws.receive_json()
    assert node.capability_calls[-1]["input"] == {"text": "Hallo.", "voice": "de_DE-thorsten"}
    assert (
        client.put(
            f"/api/personas/{persona['id']}", headers=AUTH, json={"voice": "../evil"}
        ).status_code
        == 422
    )


def test_the_persons_own_choice_speaks_where_the_persona_has_no_voice(
    client: TestClient, connect: Any
) -> None:
    node = voice_node(client, connect)
    personas = [
        client.post(
            "/api/personas",
            headers=AUTH,
            json={"name": name, "components": {"free_text": "Du sprichst kurz."}},
        ).json()["id"]
        for name in ("Stumm", "Eigen")
    ]
    client.put(f"/api/personas/{personas[1]}", headers=AUTH, json={"voice": "pokka-de"})
    client.put("/api/ui/prefs", headers=AUTH, json={"voice": "de_DE-thorsten"})
    spoken = []
    with opened(client) as ws:
        ws.receive_json()
        for persona in personas:
            conv = client.post(
                "/api/conversations", headers=AUTH, json={"persona_ref": persona}
            ).json()["id"]
            ws.send_text(
                json.dumps({"type": "speak", "id": "s", "text": "Hallo.", "conversation_id": conv})
            )
            ws.receive_json()
            ws.receive_bytes()
            ws.receive_json()
            spoken.append(node.capability_calls[-1]["input"].get("voice"))
    assert spoken == ["de_DE-thorsten", "pokka-de"]


def test_a_voice_asked_for_speaks_instead_of_the_personas(client: TestClient, connect: Any) -> None:
    node = voice_node(client, connect)
    persona = client.post(
        "/api/personas",
        headers=AUTH,
        json={"name": "Eigen", "components": {"free_text": "Du sprichst kurz."}},
    ).json()["id"]
    client.put(f"/api/personas/{persona}", headers=AUTH, json={"voice": "pokka-de"})
    client.put("/api/personas/default", headers=AUTH, json={"persona_id": persona})
    spoken = []
    with opened(client) as ws:
        ws.receive_json()
        for asked in ({}, {"voice": "tinyvoca-f01"}, {"voice": ""}):
            ws.send_text(json.dumps({"type": "speak", "id": "s", "text": "Hallo.", **asked}))
            ws.receive_json()
            ws.receive_bytes()
            ws.receive_json()
            spoken.append(node.capability_calls[-1]["input"].get("voice"))
        for wrong in ("../etc", "pokka-de\n", 7):
            ws.send_text(json.dumps({"type": "speak", "id": "x", "text": "Hallo.", "voice": wrong}))
            assert ws.receive_json()["code"] == "invalid_input"
    assert spoken == ["pokka-de", "tinyvoca-f01", None]


def test_everybody_sees_the_names_of_the_voices_and_nothing_else_of_a_node(
    client: TestClient, connect: Any, clean_db: str
) -> None:
    _id, user = make_user(clean_db, "user-b")
    assert client.get("/api/voice/names", headers=user).json() == []
    voices = ["pokka-de", "de_DE-thorsten"]
    voice_node(client, connect, voice={"speak": {"installed": True, "voices": voices}})
    assert client.get("/api/voice/names", headers=user).json() == ["de_DE-thorsten", "pokka-de"]
    assert client.get("/api/voice/names").status_code == 401


def test_a_voice_changed_while_the_socket_is_open_speaks_the_next_answer(
    client: TestClient, connect: Any
) -> None:
    """#619: the voice was cached once per socket, so a persona's new voice only came after a
    reconnect."""
    node = voice_node(client, connect)
    persona = client.post(
        "/api/personas",
        headers=AUTH,
        json={"name": "Wechsler", "components": {"free_text": "Du sprichst kurz."}},
    ).json()
    client.put(f"/api/personas/{persona['id']}", headers=AUTH, json={"voice": "de_DE-thorsten"})
    conv = client.post(
        "/api/conversations", headers=AUTH, json={"persona_ref": persona["id"]}
    ).json()

    def say(ws: Any, sid: str) -> None:
        ws.send_text(
            json.dumps(
                {"type": "speak", "id": sid, "text": "Hallo.", "conversation_id": conv["id"]}
            )
        )
        assert ws.receive_json()["type"] == "audio"
        ws.receive_bytes()
        ws.receive_json()

    with opened(client) as ws:
        ws.receive_json()
        say(ws, "s1")
        assert node.capability_calls[-1]["input"]["voice"] == "de_DE-thorsten"
        r = client.put(f"/api/personas/{persona['id']}", headers=AUTH, json={"voice": "de_DE-eva"})
        assert r.status_code == 200, r.text
        say(ws, "s2")
        assert node.capability_calls[-1]["input"]["voice"] == "de_DE-eva"


def test_a_voice_the_node_lacks_falls_back_to_its_own(client: TestClient, connect: Any) -> None:
    node = voice_node(client, connect)
    persona = client.post(
        "/api/personas",
        headers=AUTH,
        json={"name": "Sprecher", "components": {"free_text": "Du sprichst kurz."}},
    ).json()
    client.put(f"/api/personas/{persona['id']}", headers=AUTH, json={"voice": "missing-voice"})
    client.put("/api/personas/default", headers=AUTH, json={"persona_id": persona["id"]})
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "speak", "id": "s1", "text": "Hallo."}))
        assert ws.receive_json()["type"] == "audio"
    assert [c["input"] for c in node.capability_calls][-2:] == [
        {"text": "Hallo.", "voice": "missing-voice"},
        {"text": "Hallo."},
    ]


def test_the_fallback_voice_gets_its_own_spelling(client: TestClient, connect: Any) -> None:
    node = voice_node(client, connect)
    url = "/api/admin/params/voice_pronunciation"
    assert client.put(url, headers=AUTH, json={"value": True}).status_code == 200
    persona = client.post(
        "/api/personas",
        headers=AUTH,
        json={"name": "Sprecher", "components": {"free_text": "Du sprichst kurz."}},
    ).json()
    client.put(f"/api/personas/{persona['id']}", headers=AUTH, json={"voice": "pokka-missing"})
    client.put("/api/personas/default", headers=AUTH, json={"persona_id": persona["id"]})
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "speak", "id": "s1", "text": "Das Backup läuft."}))
        assert ws.receive_json()["type"] == "audio"
    assert [c["input"] for c in node.capability_calls][-2:] == [
        {"text": "Das Backup läuft.", "voice": "pokka-missing"},
        {"text": "Das Bäckapp läuft."},
    ]


def test_another_users_conversation_lends_no_voice(
    client: TestClient, connect: Any, settings: Any
) -> None:
    node = voice_node(client, connect)
    persona = client.post(
        "/api/personas",
        headers=AUTH,
        json={"name": "Sprecher", "components": {"free_text": "Du sprichst kurz."}},
    ).json()
    client.put(f"/api/personas/{persona['id']}", headers=AUTH, json={"voice": "admin-voice"})
    conv = client.post(
        "/api/conversations", headers=AUTH, json={"persona_ref": persona["id"]}
    ).json()
    other_id, other = make_user(settings.database_url, "other")
    client.put(
        f"/api/nodes/{node.node_id}/grants/{other_id}",  # type: ignore[attr-defined]
        headers=AUTH,
        json={"capabilities": ["voice.speak"]},
    )
    with opened(client, other["Authorization"].split(" ", 1)[1]) as ws:
        assert ws.receive_json() == {
            "type": "ready",
            "transcribe": False,
            "speak": True,
            "dialogue": False,
        }
        ws.send_text(
            json.dumps(
                {"type": "speak", "id": "s1", "text": "Hallo.", "conversation_id": conv["id"]}
            )
        )
        assert ws.receive_json()["type"] == "audio"
    assert node.capability_calls[-1]["input"] == {"text": "Hallo."}


def test_a_spoken_yes_reaches_no_approval(client: TestClient, connect: Any) -> None:
    """D15/D83: the socket has no path to a confirmation. Whatever is said, only a transcript
    comes back; the approval endpoints are never called and nothing changes on the node."""
    node = voice_node(client, connect, transcript="ja, mach das")
    with opened(client) as ws:
        ws.receive_json()
        for kind in ("confirm", "approve", "execute"):
            ws.send_text(json.dumps({"type": kind, "id": "x"}))
            assert ws.receive_json()["code"] == "invalid_input"
        ws.send_text(json.dumps({"type": "listen", "id": "u1"}))
        ws.send_bytes(b"\x10\x00" * 100)
        ws.send_text(json.dumps({"type": "end", "id": "u1"}))
        assert ws.receive_json()["text"] == "ja, mach das"
    assert node.execute_calls == []
    assert {c["capability"] for c in node.capability_calls} == {"voice.transcribe"}


def test_bad_messages_get_an_error_not_a_closed_socket(client: TestClient) -> None:
    with opened(client) as ws:
        ws.receive_json()
        for bad in ("not json", "[1]", json.dumps({"type": "speak", "id": "s", "text": ""})):
            ws.send_text(bad)
            assert ws.receive_json()["type"] == "error"
        ws.send_text(json.dumps({"type": "listen", "id": "u", "rate": 1}))
        assert ws.receive_json()["code"] == "invalid_input"
        ws.send_text(json.dumps({"type": "end", "id": str(uuid.uuid4())}))
        assert ws.receive_json()["code"] == "not_listening"


# --- the live dialogue (#251) -------------------------------------------------------------------

LOUD = struct.pack("<h", 3000) * 6400  # 400 ms at 16 kHz the segmenter counts as speech
QUIET = b"\x00\x00" * 14400  # 900 ms of silence: the person finished a sentence


def live_messages(ws: Any, until: str) -> list[dict[str, Any]]:
    """What the hub sends up to the first message of type ``until`` (audio frames read along)."""
    out: list[dict[str, Any]] = []
    while True:
        m = ws.receive_json()
        if m["type"] == "live_audio" and m["bytes"]:
            m["wav"] = ws.receive_bytes()
        out.append(m)
        if m["type"] == until:
            return out


def conversation_messages(conv_id: str) -> list[tuple[str, str]]:
    engine = create_engine(TEST_DB_URL)
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT role, content FROM messages WHERE conversation_id = :c ORDER BY id"),
            {"c": conv_id},
        ).all()
    engine.dispose()
    return [(r[0], r[1]) for r in rows]


def test_the_person_is_cut_at_pauses_and_a_cough_is_no_utterance() -> None:
    from topcoat_hub.voice_dialogue import Segmenter

    seg = Segmenter(16000)
    assert seg.feed(QUIET) is None and seg.buf == bytearray()  # quiet before speech: not cut
    assert seg.feed(LOUD) is None
    done = seg.feed(QUIET)
    # the last 300 ms of the quiet before go with it (a soft first sound)
    assert done is not None and len(done) == 2 * 4800 + len(LOUD) + len(QUIET)
    assert seg.feed(struct.pack("<h", 3000) * 800) is None  # 50 ms: a cough
    assert seg.feed(QUIET) is None and seg.buf == bytearray()


def test_the_role_fixes_the_language_three_times() -> None:
    from types import SimpleNamespace

    from topcoat_hub.voice_dialogue import role_options

    persona = SimpleNamespace(
        name="Haru", defaults={"gender": "female"}, example={},
        components={"free_text": "Du bist freundlich und knapp."},
    )  # fmt: skip
    opts = role_options(persona, "de", "anna", "Remph")
    assert opts["language"] == "de" and opts["name"] == "Haru" and opts["gender"] == "female"
    assert "freundlich" in opts["persona"] and "German" in opts["persona"]
    assert "German" in opts["situation"] and opts["other_name"] == "Remph"
    assert opts["voice"] == "anna"
    assert "gender" not in role_options(SimpleNamespace(
        name="X", defaults={"gender": "robot"}, example={}, components={}), "en")  # fmt: skip


def test_the_speech_model_gets_the_role_and_never_the_example_answer() -> None:
    """Live test 2026-12-05: Haru spoke Clipper's example ("… Der Container läuft.") as its answer
    to a question about containers, a check that never ran."""
    from types import SimpleNamespace

    from topcoat_hub.voice_dialogue import role_options

    example = {"de": "Na gut, ich hab nachgesehen. Der Container läuft."}
    role = {"de": "Du bist Clipper: eine verbogene Büroklammer. Du hilfst trotzdem."}
    clipper = SimpleNamespace(
        name="Clipper", defaults={}, example=example,
        components={"role": role, "evidence": True, "ask": "read_first", "length": "short",
                    "address": "du"},
    )  # fmt: skip
    persona = role_options(clipper, "de")["persona"]
    assert persona.startswith("Du bist Clipper: eine verbogene Büroklammer. Du hilfst trotzdem.")
    assert "Container" not in persona and "nachgesehen" not in persona
    assert "Beleg" not in persona and "Quelle" not in persona  # the text agent's rules stay there
    long = SimpleNamespace(
        name="X", defaults={}, example={}, components={"free_text": "Ein Satz. " * 80}
    )
    text = role_options(long, "de")["persona"]
    assert len(text) < 400 + 80 and "Ein Satz. Ein Satz." in text


def test_a_live_dialogue_streams_both_ways_and_the_transcript_joins_the_conversation(
    client: TestClient, connect: Any
) -> None:
    node = voice_node(client, connect, dialogue=True)
    node.dialogue_texts = ["Es ist ", "drei Uhr."]
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(client) as ws:
        assert ws.receive_json()["dialogue"] is True
        live = {"type": "live", "id": "l1", "rate": 16000, "language": "de"}
        ws.send_text(json.dumps({**live, "conversation_id": conv["id"]}))
        first = live_messages(ws, "live_ready")
        assert first[-1] == {"type": "live_ready", "id": "l1", "rate": 16000}
        hello = live_messages(ws, "live_audio")[-1]
        assert hello["text"] == "Hallo, " and hello["wav"][:4] == b"RIFF"
        assert struct.unpack("<I", hello["wav"][24:28])[0] == 24000  # the model's own rate
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        said = live_messages(ws, "said")
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        rest = live_messages(ws, "live_ended")
        assert rest[-1] == {"type": "live_ended", "id": "l1", "frames": 3}
        # Haru's answer may wait for the route of the person's utterance (D127 V2, #438)
        heard = [m["text"] for m in said + rest if m["type"] == "live_audio"]
        assert heard == ["Es ist ", "drei Uhr."]
    [opened_with] = node.dialogues
    assert opened_with["sample_rate"] == 16000 and opened_with["options"]["language"] == "de"
    assert "German" in opened_with["options"]["situation"]
    heard = b"".join(base64.b64decode(a["pcm"]) for a in node.dialogue_audio)
    assert heard == LOUD + QUIET and node.hung_up == [opened_with["stream_id"]]
    # the transcript per turn (D127 V3, #438): the model's "Hallo," before the person spoke is a
    # fragment (under 3 words) and not written; the person's words, then the model's answer
    # (which of the model's frames came before the person's cut depends on timing here; the
    # exact turns are tested against fixed timing in test_voice_hold.py)
    lines = conversation_messages(conv["id"])
    assert ("user", "wie spät ist es") in lines and len(lines) <= 3
    assistant = [c for r, c in lines if r == "assistant"]
    assert assistant and all(len(c.split()) >= 3 for c in assistant)
    assert " ".join(assistant) in "Hallo, Es ist drei Uhr."


def test_an_incognito_dialogue_writes_and_reads_nothing(client: TestClient, connect: Any) -> None:
    node = voice_node(client, connect, dialogue=True)
    node.dialogue_texts = ["Gut."]
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(client) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "conversation_id": conv["id"], "incognito": True}
        ws.send_text(json.dumps(live))
        live_messages(ws, "live_audio")
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        seen = live_messages(ws, "live_ended")
    assert not [m for m in seen if m["type"] == "said"]
    assert conversation_messages(conv["id"]) == []
    assert not [c for c in node.capability_calls if c["capability"] == "voice.transcribe"]
    assert audit_rows() == []


def test_the_persona_gives_the_dialogue_its_voice_and_one_the_node_lacks_is_dropped(
    client: TestClient, connect: Any
) -> None:
    node = voice_node(client, connect, dialogue=True)
    persona = client.post(
        "/api/personas",
        headers=AUTH,
        json={"name": "Haru", "components": {"free_text": "Du sprichst kurz und warm."}},
    ).json()
    client.put(f"/api/personas/{persona['id']}", headers=AUTH, json={"voice": "missing-voice"})
    conv = client.post(
        "/api/conversations", headers=AUTH, json={"persona_ref": persona["id"]}
    ).json()
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "live", "id": "l1", "conversation_id": conv["id"]}))
        live_messages(ws, "live_ready")
        ws.send_text(json.dumps({"type": "cancel", "id": "l1"}))  # ends at once
        assert live_messages(ws, "live_ended")[-1]["frames"] >= 1
    first, second = node.dialogues
    assert first["options"]["voice"] == "missing-voice" and "voice" not in second["options"]
    assert second["options"]["name"] == "Haru" and "warm" in second["options"]["persona"]
    assert node.cancels == [second["stream_id"]]


def test_without_a_dialogue_node_or_when_it_is_busy_the_dialogue_ends_with_why(
    client: TestClient, connect: Any
) -> None:
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "live", "id": "l1"}))
        ended = live_messages(ws, "live_ended")[-1]
        assert ended["error"]["code"] == "no_voice_node" and ended["frames"] == 0
    node = voice_node(client, connect, dialogue=True)
    node.dialogue_error = {"code": "busy", "message": "the node is busy (gaming)"}
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "live", "id": "l2"}))
        assert live_messages(ws, "live_ended")[-1]["error"]["code"] == "busy"
        ws.send_text(json.dumps({"type": "live", "id": "l3", "rate": 4000}))
        assert ws.receive_json()["code"] == "invalid_input"


def test_one_dialogue_per_conversation(client: TestClient, connect: Any) -> None:
    voice_node(client, connect, dialogue=True)
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(client) as ws, opened(client) as other:
        ws.receive_json()
        other.receive_json()
        ws.send_text(json.dumps({"type": "live", "id": "l1", "conversation_id": conv["id"]}))
        live_messages(ws, "live_ready")
        ws.send_text(json.dumps({"type": "live", "id": "l2"}))
        assert live_messages(ws, "error")[-1]["code"] == "busy"  # one per socket
        other.send_text(json.dumps({"type": "live", "id": "o1", "conversation_id": conv["id"]}))
        assert live_messages(other, "live_ended")[-1]["error"]["code"] == "busy"
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        live_messages(ws, "live_ended")


# --- the hand-over to the text agent (#253) -----------------------------------------------------


def agent_messages(ws: Any, until: str) -> list[dict[str, Any]]:
    """Like ``live_messages``, with the agent's spoken pieces read along."""
    out: list[dict[str, Any]] = []
    while True:
        m = ws.receive_json()
        if m["type"] in ("live_audio", "agent_audio") and m["bytes"]:
            m["wav"] = ws.receive_bytes()
        out.append(m)
        if m["type"] == until:
            return out


def test_a_question_for_the_agent_is_a_chat_turn_spoken_in_the_personas_voice(
    client: TestClient, connect: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.fakenode import online_node
    from topcoat_hub import voice_agent

    # no filler: on a slow runner the first sentence can come after FILLER_AFTER, and the filler
    # is not part of the answer this test compares (the filler has its own test)
    monkeypatch.setattr(voice_agent, "FILLER_AFTER", 3600)
    from tests.policy_helpers import use_model_everywhere

    model = online_node(client, connect, "node-a", loaded=["small"])
    use_model_everywhere(client, "small")
    node = voice_node(client, connect, transcript="Was steht im Projekt Umzug?", dialogue=True)
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(client) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
        ws.send_text(json.dumps(live))
        live_messages(ws, "live_ready")
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        got = agent_messages(ws, "agent_answer")
        spoken = [m for m in got if m["type"] == "agent_audio"]
        assert spoken and all(m["wav"] == WAV_OUT for m in spoken)
        answer = got[-1]
        assert answer["id"] == "l1" and isinstance(answer["first_word_ms"], int)
        assert "error" not in answer and "card" not in answer
        said = agent_messages(ws, "said")[-1]
        assert said["who"] == "person" and said["text"] == "Was steht im Projekt Umzug?"
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        agent_messages(ws, "live_ended")
    # the answer is the chat's: the person's message once, then the agent's answer (stored as
    # every answer is); the pieces spoken are its text
    full = client.get(f"/api/conversations/{conv['id']}", headers=AUTH).json()
    users = [m["content"] for m in full["messages"] if m["role"] == "user"]
    assert users == ["Was steht im Projekt Umzug?"]
    stored = [m for m in full["messages"] if m["role"] == "assistant" and m["status"] == "complete"]
    assert stored and f"Antwort von {model.node_id[:8]}" in stored[-1]["content"]
    assert " ".join(m["text"] for m in spoken) == " ".join(pieces(stored[-1]["content"]))
    texts = [c["input"]["text"] for c in node.capability_calls if c["capability"] == "voice.speak"]
    assert texts == [m["text"] for m in spoken]


def test_an_incognito_dialogue_hands_nothing_to_the_agent(client: TestClient, connect: Any) -> None:
    calls: list[str] = []

    async def answer(user: Any, conv: Any, text: str) -> Any:
        calls.append(text)
        yield "done", {}

    client.app.state.voice.answer = answer  # type: ignore[attr-defined]
    voice_node(client, connect, transcript="Was steht im Projekt Umzug?", dialogue=True)
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(client) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "conversation_id": conv["id"], "incognito": True}
        ws.send_text(json.dumps(live))
        live_messages(ws, "live_ready")
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        got = agent_messages(ws, "live_ended")
    assert calls == [] and not any(m["type"].startswith("agent_") for m in got)


@pytest.mark.parametrize("stop", ["live_end", "cancel"])
def test_a_dialogue_called_off_while_the_model_loads_still_ends_for_the_client(
    client: TestClient, connect: Any, stop: str
) -> None:
    node = voice_node(client, connect, dialogue=True)
    node.dialogue_loading = True
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "live", "id": "l1"}))

        def opened_on_node() -> None:
            assert len(node.dialogues) == 1

        def cancelled_on_node() -> None:
            assert node.cancels == [node.dialogues[0]["stream_id"]]

        eventually(opened_on_node)  # the model loads now
        ws.send_text(json.dumps({"type": stop, "id": "l1"}))
        assert live_messages(ws, "live_ended")[-1] == {
            "type": "live_ended",
            "id": "l1",
            "frames": 0,
        }
        eventually(cancelled_on_node)
        node.dialogue_loading = False
        ws.send_text(json.dumps({"type": "live", "id": "l2"}))  # the place is free again
        assert live_messages(ws, "live_ready")[-1]["id"] == "l2"
        ws.send_text(json.dumps({"type": "cancel", "id": "l2"}))
        live_messages(ws, "live_ended")


def test_audio_faster_than_real_time_stays_within_what_the_transcript_can_read() -> None:
    import asyncio

    from topcoat_hub import voice_dialogue as vd

    assert vd.MAX_UTTERANCE_BYTES == MAX_PCM_BYTES  # voice.transcribe refuses anything longer
    sent: list[str] = []
    read: list[int] = []
    gate = asyncio.Event()

    class Session:
        async def send(self, msg: dict[str, Any]) -> None:
            sent.append(msg["type"])

    async def transcribe(pcm: bytes, rate: int, language: str) -> str:
        read.append(len(pcm))
        await gate.wait()
        return "x"

    async def nothing(*_: Any) -> None:
        return None

    async def run() -> None:
        d = vd.LiveDialogue(
            Session(),
            "s",
            48000,
            "de",
            None,
            False,
            nothing,
            nothing,
            nothing,
            transcribe,  # type: ignore[arg-type]
        )
        d.segmenter = vd.Segmenter(48000)
        loud = struct.pack("<h", 3000) * (48000 * 200)  # 200 s of speech in one frame
        await d.audio(loud)
        await asyncio.sleep(0)
        # cut below the cap, and at most 4 wait with their samples; the rest are skipped
        assert read and max(read) <= 2 * 48000 * 30 and max(read) <= MAX_PCM_BYTES
        assert len(d._tasks) <= vd.MAX_WAITING_UTTERANCES
        assert sent.count("dialogue_audio") == len(loud) // vd.MAX_CHUNK_BYTES + 1
        gate.set()
        await asyncio.gather(*d._tasks)

    asyncio.run(run())


def test_a_client_lost_while_a_frame_is_passed_on_stops_the_model() -> None:
    import asyncio

    from topcoat_hub import voice_dialogue as vd

    sent: list[str] = []

    class Session:
        def close_stream(self, _: str) -> None:
            return None

        async def send(self, msg: dict[str, Any]) -> None:
            sent.append(msg["type"])

    async def gone(*_: Any) -> None:
        raise RuntimeError("the client socket is closed")

    async def nothing(*_: Any) -> None:
        return None

    async def run() -> None:
        d = vd.LiveDialogue(
            Session(),
            "s",
            16000,
            "de",
            None,
            True,
            gone,
            nothing,
            nothing,
            None,  # type: ignore[arg-type]
        )
        await d.queue.put({"type": "dialogue_frame", "body": {"stream_id": "s", "seq": 0}})
        await d.begin()
        assert d.pump is not None
        with contextlib.suppress(RuntimeError):
            await d.pump
        assert d.ended.is_set() and sent == ["proxy_cancel"]

    asyncio.run(run())


# --- long answers go on in the background, the voice row (D127, 2026-12-04) --------------------


def slow_answer(after: float, text: str) -> Any:
    async def answer(user: Any, conv: Any, said: str) -> Any:
        await asyncio.sleep(after)
        yield "delta", text
        yield "done", {"content": text}

    return answer


def test_a_slow_answer_goes_on_in_the_background_and_is_announced_in_the_dialogue(
    client: TestClient, connect: Any
) -> None:
    from topcoat_hub import voice_agent

    client.app.state.voice.answer = slow_answer(0.6, "Drei Nodes laufen. Einer ist voll.")  # type: ignore[attr-defined]
    client.app.state.voice.background_after = lambda: 0.1  # type: ignore[attr-defined]
    voice_node(client, connect, transcript="Was steht im Projekt Umzug?", dialogue=True)
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(client) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
        ws.send_text(json.dumps(live))
        live_messages(ws, "live_ready")
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        moved = agent_messages(ws, "agent_answer")
        assert [m["text"] for m in moved if m["type"] == "agent_audio"] == [
            voice_agent.BACKGROUND["de"]
        ]
        assert moved[-1]["background"] == "moved" and moved[-1]["first_word_ms"] is None
        late = agent_messages(ws, "agent_answer")
        assert [m["text"] for m in late if m["type"] == "agent_audio"] == [
            voice_agent.READY["de"],
            "Drei Nodes laufen.",
            "Einer ist voll.",
        ]
        assert late[-1]["background"] == "done" and isinstance(late[-1]["first_word_ms"], int)
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        agent_messages(ws, "live_ended")
    items = client.get("/api/inbox", headers=AUTH).json()["items"]
    assert not [i for i in items if i["kind"] == "voice_answer"]  # it was told in the voice


def test_a_late_answer_after_the_dialogue_ended_leaves_a_note_in_the_inbox(
    client: TestClient, connect: Any
) -> None:
    client.app.state.voice.answer = slow_answer(0.8, "Die Platte hat noch zwei Prozent.")  # type: ignore[attr-defined]
    client.app.state.voice.background_after = lambda: 0.1  # type: ignore[attr-defined]
    voice_node(client, connect, transcript="Was steht im Projekt Umzug?", dialogue=True)
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(client) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "language": "en", "conversation_id": conv["id"]}
        ws.send_text(json.dumps(live))
        live_messages(ws, "live_ready")
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        assert agent_messages(ws, "agent_answer")[-1]["background"] == "moved"
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        agent_messages(ws, "live_ended")

    def noted() -> list[dict[str, Any]]:
        items = client.get("/api/inbox", headers=AUTH).json()["items"]
        return [i for i in items if i["kind"] == "voice_answer"]

    def one() -> dict[str, Any]:
        found = noted()
        assert len(found) == 1
        return found[0]

    item = eventually(one, timeout=5)
    assert item["title"] == "Answer to your question: Was steht im Projekt Umzug?"
    assert item["summary"] == "Die Platte hat noch zwei Prozent."
    assert item["ref"] == {"module": "page.chat", "props": {"id": conv["id"]}}


def test_a_spoken_answer_uses_the_voice_row_and_falls_back_to_the_chat_row(
    client: TestClient, connect: Any
) -> None:
    from tests.fakenode import online_node

    def put_rows(client: TestClient, **rows: Any) -> None:
        r = client.put("/api/scheduling/applications", headers=AUTH, json={"rows": rows})
        assert r.status_code == 200, r.text

    chat_node = online_node(client, connect, "node-a", loaded=["small"])
    voice_model = online_node(client, connect, "node-b", loaded=["fast"])
    node = voice_node(client, connect, transcript="Was steht im Projekt Umzug?", dialogue=True)

    def ask() -> str:
        conv = client.post("/api/conversations", headers=AUTH, json={}).json()
        with opened(client) as ws:
            ws.receive_json()
            live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
            ws.send_text(json.dumps(live))
            live_messages(ws, "live_ready")
            ws.send_bytes(LOUD)
            ws.send_bytes(QUIET)
            agent_messages(ws, "agent_answer")
            ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
            agent_messages(ws, "live_ended")
        full = client.get(f"/api/conversations/{conv['id']}", headers=AUTH).json()
        return [m for m in full["messages"] if m["role"] == "assistant"][-1]["content"]

    rows = {"chat": {"models": ["small"], "nodes": ["node-a"]}}
    put_rows(client, **rows, voice={"models": ["fast"], "nodes": ["node-b"]})
    assert f"Antwort von {voice_model.node_id[:8]}" in ask()
    view = client.get("/api/scheduling/applications", headers=AUTH).json()
    assert view["channel_keys"] == ["voice"] and view["preview"]["voice"]["model"] == "fast"
    put_rows(client, **rows)  # an empty voice row: a spoken answer follows the chat's row
    assert f"Antwort von {chat_node.node_id[:8]}" in ask()
    view = client.get("/api/scheduling/applications", headers=AUTH).json()
    assert view["preview"]["voice"]["model"] == "small"
    assert node.capability_calls  # the voice node spoke


# --- diagnostics of the live dialogue (D127 "One conversation" V4, #438) ----------------------


def diag_events(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [m for m in messages if m["type"] == "diag"]


def test_an_admin_hears_each_utterance_of_the_dialogue_without_its_words(
    client: TestClient, connect: Any, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="topcoat_hub.voice_dialogue")
    node = voice_node(client, connect, dialogue=True)
    node.dialogue_texts = ["Gut, ", "danke."]
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "live", "id": "l1", "conversation_id": conv["id"]}))
        seen = live_messages(ws, "live_ready")
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        while not [m for m in seen if m["type"] == "diag" and m["event"] == "utterance"]:
            seen += live_messages(ws, "diag")
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        seen += live_messages(ws, "live_ended")
    events = diag_events(seen)
    assert [e["event"] for e in events] == ["start", "utterance", "end"]
    start, utterance, end = events
    assert start["id"] == "l1" and start["node"] == node.node_id  # type: ignore[attr-defined]
    assert start["voice"] == "default" and start["voice_missing"] is False
    # the agent's answers are spoken on the dialogue's own node: one voice (D127 V1)
    assert start["speak_node"] == node.node_id and start["one_voice"] is True  # type: ignore[attr-defined]
    assert start["transcript"] is True and start["load_ms"] >= 0
    assert utterance["route"] == "haru" and utterance["reason"] == "small_talk"
    assert utterance["n"] == 1 and utterance["words"] == 4 and utterance["speech_ms"] == 400
    assert utterance["whisper_ms"] >= 0 and utterance["haru_dropped"] == 0
    assert end["frames"] == 3 and end["passed"] == 3 and end["utterances"] == 1
    assert end["error"] is None
    # never the spoken words, neither to the client nor into the log
    for said in ("wie spät", "Gut", "danke"):
        assert said not in json.dumps(events)
        assert said not in caplog.text
    assert "voice dialogue utterance" in caplog.text and "route=haru" in caplog.text


def test_a_person_who_is_no_admin_gets_no_diagnostics(
    client: TestClient, connect: Any, settings: Any
) -> None:
    node = voice_node(client, connect, dialogue=True)
    other_id, other = make_user(settings.database_url, "other")
    client.put(
        f"/api/nodes/{node.node_id}/grants/{other_id}",  # type: ignore[attr-defined]
        headers=AUTH,
        json={"capabilities": ["voice.dialogue", "voice.transcribe"]},
    )
    with opened(client, other["Authorization"].split(" ", 1)[1]) as ws:
        assert ws.receive_json()["dialogue"] is True
        ws.send_text(json.dumps({"type": "live", "id": "l1", "incognito": True}))
        seen = live_messages(ws, "live_ready")
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        seen += live_messages(ws, "live_ended")
    assert seen[-1].get("error") is None and diag_events(seen) == []


def test_two_turns_get_one_answer_each_small_talk_from_haru_and_a_question_from_the_agent(
    client: TestClient, connect: Any
) -> None:
    """The scripted two-turn case of scripts/dev/voice_dialogue_check.py against a fake node (D127
    "One conversation" V6, #438): small talk is Haru's alone, "Topcoat, ..." the agent's alone."""
    client.app.state.voice.answer = slow_answer(0.0, "Zwei Nodes laufen gerade.")  # type: ignore[attr-defined]
    node = voice_node(client, connect, transcript="Hallo, wie geht es dir heute?", dialogue=True)
    # one frame of the model per piece of audio: silent while the person speaks, then its answer
    node.dialogue_texts = ["", "Gut, danke, und dir?", "", "Das weiß ich leider nicht."]
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()

    def until_utterance(ws: Any, n: int) -> list[dict[str, Any]]:
        got: list[dict[str, Any]] = []
        while not [m for m in got if m["type"] == "diag" and m.get("n") == n]:
            got += agent_messages(ws, "diag")
        return got

    with opened(client) as ws:
        ws.receive_json()
        live = {"type": "live", "id": "l1", "language": "de", "conversation_id": conv["id"]}
        ws.send_text(json.dumps(live))
        live_messages(ws, "live_ready")
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        first = until_utterance(ws, 1)
        node.capability_answers["voice.transcribe"] = {
            "text": "Topcoat, welche Nodes laufen gerade?",
            "language": "de",
        }
        ws.send_bytes(LOUD)
        ws.send_bytes(QUIET)
        second = until_utterance(ws, 2)
        if not [m for m in second if m["type"] == "agent_answer"]:
            second += agent_messages(ws, "agent_answer")
        ws.send_text(json.dumps({"type": "live_end", "id": "l1"}))
        rest = agent_messages(ws, "live_ended")
    turn1 = [m for m in first if m["type"] == "diag" and m["event"] == "utterance"][-1]
    turn2 = [m for m in second if m["type"] == "diag" and m["event"] == "utterance"][-1]
    assert turn1["route"] == "haru" and turn1["reason"] == "small_talk"
    assert turn2["route"] == "agent" and turn2["reason"] == "wake" and turn2["haru_dropped"] >= 1
    haru = [m["text"] for m in first + second + rest if m["type"] == "live_audio" and m["text"]]
    agent = [m["text"] for m in first + second + rest if m["type"] == "agent_audio"]
    # its greeting, then its answer to the small talk; its answer to the question never heard
    assert haru == ["Hallo, ", "Gut, danke, und dir?"]
    assert agent == ["Zwei Nodes laufen gerade."]
    # the transcript per turn (V3): the greeting is a fragment; the agent's chat turn (a fake
    # here) stores the question and its answer itself
    assert conversation_messages(conv["id"]) == [
        ("user", "Hallo, wie geht es dir heute?"),
        ("assistant", "Gut, danke, und dir?"),
    ]


def test_a_voice_socket_signed_in_with_a_key_closes_once_the_key_is_revoked(
    client: TestClient, settings: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from topcoat_hub.api import voice as voice_api

    monkeypatch.setattr(voice_api, "RECHECK_SECONDS", 0.05)
    _, other = make_user(settings.database_url, "other")
    with opened(client, other["Authorization"].split(" ", 1)[1]) as ws:
        assert ws.receive_json()["type"] == "ready"
        time.sleep(0.2)
        ws.send_text(json.dumps({"type": "ping"}))
        assert ws.receive_json() == {"type": "pong"}
        engine = create_engine(TEST_DB_URL)
        with engine.begin() as conn:
            conn.execute(text("UPDATE api_keys SET revoked_at = now()"))
        engine.dispose()
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_text()
    assert closed.value.code == 4401


def test_a_voice_socket_with_the_admin_token_is_not_rechecked(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from topcoat_hub.api import voice as voice_api

    monkeypatch.setattr(voice_api, "RECHECK_SECONDS", 0.01)
    with opened(client) as ws:
        assert ws.receive_json()["type"] == "ready"
        time.sleep(0.1)
        ws.send_text(json.dumps({"type": "ping"}))
        assert ws.receive_json() == {"type": "pong"}


def test_an_ended_sign_in_ends_the_socket_even_while_a_send_is_stuck(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # a client that stops reading holds a send (and the send lock) forever: the guard must still
    # stop the serving instead of waiting for the lock
    from types import SimpleNamespace

    from topcoat_hub.api import voice as voice_api

    monkeypatch.setattr(voice_api, "CLOSE_WAIT_SECONDS", 0.05)

    class StuckSocket:
        def __init__(self) -> None:
            self.closed: list[int] = []

        async def receive(self) -> dict[str, Any]:
            await asyncio.Event().wait()  # the client sends nothing
            raise AssertionError("unreachable")

        async def close(self, code: int, reason: str = "") -> None:
            self.closed.append(code)

    async def ended() -> bool:
        return False

    async def scenario() -> list[int]:
        ws = StuckSocket()
        session = voice_api.VoiceSession(
            ws,  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            SimpleNamespace(),  # type: ignore[arg-type]
            SimpleNamespace(id="u"),  # type: ignore[arg-type]
            signed_in=ended,
            recheck_seconds=0.01,
        )
        await session.send_lock.acquire()  # a send that never finishes
        await asyncio.wait_for(session.run(), 2)
        return ws.closed

    assert asyncio.run(scenario()) == []  # not closed (the lock is held), but no longer served


# --- warming the dialogue model up when the Voice page opens (D127 speed plan) ------------------


def test_the_voice_page_warms_the_dialogue_node_once_a_while(
    client: TestClient, connect: Any
) -> None:
    with opened(client) as ws:  # no dialogue node: nothing happens, nothing is answered
        ws.receive_json()
        ws.send_text(json.dumps({"type": "warm", "language": "de"}))
    node = voice_node(client, connect, dialogue=True)
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "warm", "language": "en"}))
        eventually(lambda: _one(node.warmed))
        ws.send_text(json.dumps({"type": "warm", "language": "en"}))  # a moment later: no second
        ws.send_text(json.dumps({"type": "warm", "language": "xx-bad!"}))
        assert ws.receive_json()["code"] == "invalid_input"
    assert node.warmed == [{"language": "en"}]


def _one(items: list[Any]) -> None:
    assert len(items) == 1


def _fails_once(real: Any) -> Any:
    """What a full database pool does to one call; the next one works."""
    calls = 0

    async def call(*args: Any, **more: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TimeoutError("QueuePool limit reached")
        return await real(*args, **more)

    return call


def test_an_unexpected_error_costs_one_answer_not_the_voice_of_the_socket(
    client: TestClient, connect: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    voice_node(client, connect)
    service = client.app.state.voice  # type: ignore[attr-defined]
    monkeypatch.setattr(service, "voice_of", _fails_once(service.voice_of))
    monkeypatch.setattr(service, "transcribe", _fails_once(service.transcribe))
    with opened(client) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_text(json.dumps({"type": "speak", "id": "a1", "text": "Eins."}))
        failed = ws.receive_json()
        assert (failed["type"], failed["id"], failed["code"]) == ("error", "a1", "error")
        assert "QueuePool" not in failed["message"]
        ws.send_text(json.dumps({"type": "speak", "id": "a2", "text": "Zwei."}))
        assert (ws.receive_json()["type"], ws.receive_bytes()) == ("audio", WAV_OUT)
        assert ws.receive_json() == {"type": "spoken", "id": "a2", "pieces": 1}
        for rid, answer in (("r1", "error"), ("r2", "transcript")):
            ws.send_text(json.dumps({"type": "listen", "id": rid, "rate": 16000}))
            ws.send_bytes(b"\x00\x01" * 800)
            ws.send_text(json.dumps({"type": "end", "id": rid}))
            heard = ws.receive_json()
            assert (heard["type"], heard["id"]) == (answer, rid)


def test_a_live_dialogue_that_fails_unexpectedly_says_it_is_over(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def start_live(*_: Any, **__: Any) -> None:
        raise TimeoutError("QueuePool limit reached")

    monkeypatch.setattr(client.app.state.voice, "start_live", start_live)  # type: ignore[attr-defined]
    with opened(client) as ws:
        assert ws.receive_json()["type"] == "ready"
        ws.send_text(json.dumps({"type": "live", "id": "l1", "rate": 16000}))
        ended = ws.receive_json()
    assert (ended["type"], ended["id"], ended["error"]["code"]) == ("live_ended", "l1", "error")


def test_a_dialogue_that_fails_before_it_began_is_stopped_and_frees_its_conversation(
    client: TestClient, connect: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The client hears live_ended, so it must be over on the node too, and the next one starts."""
    from topcoat_hub.voice_dialogue import LiveDialogue

    node = voice_node(client, connect, dialogue=True)
    monkeypatch.setattr(LiveDialogue, "begin", _fails_once_method(LiveDialogue.begin))
    conv = client.post("/api/conversations", headers=AUTH, json={}).json()
    live = {"type": "live", "rate": 16000, "conversation_id": conv["id"]}
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({**live, "id": "l1"}))
        assert live_messages(ws, "live_ended")[-1]["error"]["code"] == "error"

        def stopped_on_node() -> None:
            assert node.cancels == [node.dialogues[0]["stream_id"]]

        eventually(stopped_on_node)
        ws.send_text(json.dumps({**live, "id": "l2"}))
        assert live_messages(ws, "live_audio")[-1]["id"] == "l2"


def _fails_once_method(real: Any) -> Any:
    once = _fails_once(real)

    async def method(self: Any, *args: Any) -> Any:
        return await once(self, *args)

    return method


def test_nothing_more_is_spoken_once_the_client_left() -> None:
    """The speaker ends with the socket: what still waits must not cost the node a synthesis."""
    from types import SimpleNamespace

    from topcoat_hub.api import voice as voice_api

    spoken: list[str] = []
    speaking = asyncio.Event()

    class Service:
        async def voice_of(self, *_: Any) -> None:
            return None

        async def speak(self, _caller: Any, part: str, _voice: Any) -> bytes:
            spoken.append(part)
            speaking.set()
            await asyncio.sleep(0.01)
            return WAV_OUT

    class Gone:
        async def send_text(self, _text: str) -> None:
            raise WebSocketDisconnect(1006)

    async def scenario() -> bool:
        session = voice_api.VoiceSession(
            Gone(),  # type: ignore[arg-type]
            Service(),  # type: ignore[arg-type]
            SimpleNamespace(user_id=uuid.uuid4()),  # type: ignore[arg-type]
            SimpleNamespace(id="u"),  # type: ignore[arg-type]
        )
        speaker = asyncio.create_task(session._speaker())
        for text_ in ("Eins.", "Zwei.", "Drei."):
            await session._speak(text_, {"text": text_})
        await asyncio.wait_for(speaking.wait(), 2)
        speaker.cancel()
        await asyncio.wait({speaker}, timeout=1)
        return speaker.cancelled()

    assert asyncio.run(scenario())
    assert spoken == ["Eins."]


def test_the_recogniser_gets_the_names_that_may_come_up(client: TestClient, connect: Any) -> None:
    caps = json.loads(json.dumps(VOICE_CAPS))
    caps[0]["input_schema"]["properties"]["words"] = {"type": "string", "maxLength": 600}
    node = voice_node(client, connect, caps=caps)
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "listen", "id": "u1", "rate": 16000}))
        ws.send_bytes(b"\x10\x00" * 1600)
        ws.send_text(json.dumps({"type": "end", "id": "u1"}))
        assert ws.receive_json()["text"] == "wie spät ist es"
    sent = node.capability_calls[-1]["input"]
    assert "Topcoat" in sent["words"] and "voice" in sent["words"]


def test_words_with_control_characters_never_reach_the_node(
    client: TestClient, connect: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    caps = json.loads(json.dumps(VOICE_CAPS))
    caps[0]["input_schema"]["properties"]["words"] = {
        "type": "string",
        "maxLength": 600,
        "not": {"pattern": "[\\x00-\\x1f\\x7f-\\x9f]"},  # as the node declares it
    }
    node = voice_node(client, connect, caps=caps)
    monkeypatch.setattr("topcoat_hub.voice.word_list", lambda _nodes: "Topcoat, attic\n")
    with opened(client) as ws:
        ws.receive_json()
        ws.send_text(json.dumps({"type": "listen", "id": "u1", "rate": 16000}))
        ws.send_bytes(b"\x10\x00" * 1600)
        ws.send_text(json.dumps({"type": "end", "id": "u1"}))
        answer = ws.receive_json()
    assert (answer["type"], answer["code"]) == ("error", "invalid_input")
    assert not node.capability_calls


def test_the_word_list_is_bounded_and_never_taken_for_speech() -> None:
    assert len(word_list([f"machine-{i}" for i in range(99)])) <= 600
    words = word_list(["tools-attic", "node-attic", "cellar"])
    assert words.count("attic") == 1 and "cellar" in words and "tools-" not in words
    assert only_words("Topcoat, Nodes, Node, Container.", words)
    assert not only_words("Topcoat", words)
    assert not only_words("Welche Nodes sind online?", words)
    assert not only_words("Docker Container Update", words)


def test_an_answer_that_names_machines_is_not_taken_for_the_word_list() -> None:
    words = word_list(["living-room-pc", "tools-attic", "tools-cellar", "tools-garage"])
    for said in ("living-room-pc", "Living Room PC.", "Attic, cellar, garage."):
        assert not only_words(said, words)
    assert not only_words("Jellyfin, living-room-pc", words)
    assert not only_words("Plex, Jellyfin, living-room", words)
    assert only_words("Plex, Jellyfin, living-room-pc.", words)
    # the recogniser can break off inside a name
    assert only_words("Akte, Plex, Jellyfin, living", words)
    assert only_words(words, words)
