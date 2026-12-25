"""Intake for Gemini packets a person pastes by hand (spec section 7, "Gemini bridge flow").

A packet is one JSON object: {"step": ..., "input_id": ..., "output": ...}. The first two are copied from the
prompt and tie the answer to one video's current input; `output` must pass the schema the step's handler uses.
The router consumes the stored row in place of a model call. ContentOS never calls Gemini.
"""
from __future__ import annotations

import json
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb
from pydantic import ValidationError

from contentos import db
from contentos.pipeline.handlers import ModelInput, Pipeline
from contentos.pipeline.machine import Context, QualityFloor
from contentos.pipeline.retained import store_accepted_script
from contentos.router.router import packet_hash, system_prompt
from contentos.router.tasks import TASKS

# The video states from which each step's next model call is still to be made.
STEP_STATES = {"packaging_ideas": ("queued", "packaging"), "scene_script": ("scripting",)}
# A Short cut from an episode writes its packaging with a cheaper task that takes no packets.
NOT_FOR = "derivative_short"
MAX_PACKET_CHARS = 500_000
INPUT_ID_CHARS = 16
NO_PROVIDER_HOLD = "retries ran out: no provider is configured"


class PacketError(ValueError):
    """Why a packet was refused, in words for the person who pasted it."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _request(conn: psycopg.Connection, video: dict, step: str, pipeline: Pipeline) -> tuple[ModelInput, str]:
    ctx = Context(conn, video, None, "gemini-intake", "")
    build = pipeline.packaging_request if step == "packaging_ideas" else pipeline.script_request
    try:
        request = build(ctx)
    except QualityFloor as e:
        raise PacketError(f"this video cannot take a packet yet: {e}", 409) from e
    return request, packet_hash(TASKS[request.task], request.payload, request.output)


def build_prompt(request: ModelInput, input_hash: str) -> str:
    envelope = json.dumps({"step": request.task, "input_id": input_hash[:INPUT_ID_CHARS], "output": "OBJECT"})
    prompt = (
        f"{system_prompt(TASKS[request.task], request.output)}\n\n"
        "Wrap your answer. The one JSON object you reply with is exactly this, with \"OBJECT\" replaced by the "
        f"object that matches the schema above, and step and input_id copied unchanged:\n{envelope}\n\n"
        f"Input:\n{json.dumps(request.payload, sort_keys=True, ensure_ascii=False, default=str)}"
    )
    if request.task == "scene_script" and request.payload.get("previous_draft"):
        prompt += (
            "\n\nThe previous accepted script is in previous_draft. Keep that content, including any "
            "figure cleanup and hook fixes, unless this prompt's faults or other fields require a change."
        )
    return prompt


def _parse(text: str, request: ModelInput, input_hash: str) -> dict:
    if len(text) > MAX_PACKET_CHARS:
        raise PacketError(f"the packet is over {MAX_PACKET_CHARS} characters")
    # Code fences or a sentence around the object are how chat answers arrive.
    start, end = text.find("{"), text.rfind("}")
    if not 0 <= start < end:
        raise PacketError("the packet has no JSON object in it")
    try:
        packet = json.loads(text[start:end + 1])
    except ValueError as e:
        raise PacketError(f"the packet is not valid JSON: {e}") from e
    if not isinstance(packet, dict) or set(packet) != {"step", "input_id", "output"}:
        raise PacketError('the packet must be one JSON object with exactly "step", "input_id" and "output"; '
                          "copy the prompt again and paste the whole answer")
    if packet["step"] != request.task:
        raise PacketError(f"this packet is for the step {str(packet['step'])[:40]!r}, not {request.task!r}")
    if packet["input_id"] != input_hash[:INPUT_ID_CHARS]:
        raise PacketError("this packet answers a different input (another video, or an earlier draft); "
                          "copy the current prompt and ask Gemini again")
    if "\\u0000" in json.dumps(packet["output"]):
        raise PacketError("the packet contains a null character")
    return packet["output"]


def _validate(output: Any, request: ModelInput) -> None:
    try:
        result = request.output.model_validate_json(json.dumps(output))
    except ValidationError as e:
        faults = [f"{'.'.join(map(str, err['loc'])) or 'output'}: {err['msg']}" for err in e.errors()]
        more = f" (and {len(faults) - 5} more)" if len(faults) > 5 else ""
        raise PacketError(f"output does not match the {request.task} schema: {'; '.join(faults[:5])}{more}") from e
    if request.task == "scene_script":
        known = {s["url"] for s in request.payload["sources"]}
        if unknown := sorted({u for scene in result.scenes for u in scene.citations} - known):
            raise PacketError(f"output cites sources that are not in this video's input: {', '.join(unknown[:3])}")
        from contentos.quality import script_rsi

        target_wpm = float(request.payload.get("target_wpm") or 160)
        scenes = [
            {
                "scene_no": n,
                "composition_id": s.composition_id,
                "narration": s.narration,
                "props": s.props,
                "sfx": [c.model_dump() for c in s.sfx] if s.sfx else [],
            }
            for n, s in enumerate(result.scenes, 1)
        ]
        if faults := script_rsi.draft_faults(scenes, target_wpm=target_wpm, thesis=result.thesis):
            raise PacketError("RSI script rules: " + "; ".join(faults[:5]))


class GeminiIntake:
    def __init__(self, db_url: str | None = None, pipeline: Pipeline | None = None):
        self._db_url, self._pipeline = db_url, pipeline or Pipeline()

    def requests(self) -> list[dict]:
        """Every video whose next packaging or script draft can be supplied by hand, with its prompt."""
        states = sorted({s for group in STEP_STATES.values() for s in group})
        found = []
        with db.connect(self._db_url) as conn:
            videos = conn.execute(
                "SELECT v.*, c.brand_name, c.autopilot::text AS autopilot FROM videos v "
                "JOIN channels c ON c.id = v.channel_id WHERE v.state = ANY (%s::video_state[]) "
                "AND v.kind <> %s ORDER BY v.created_at DESC LIMIT 30", (states, NOT_FOR)).fetchall()
            for video in videos:
                step = next(s for s, group in STEP_STATES.items() if video["state"] in group)
                item = {
                    "video_id": str(video["id"]), "title": video["title"], "channel_name": video["brand_name"],
                    "state": video["state"], "step": step, "channel_paused": video["autopilot"] == "paused",
                    "hold_reason": video["hold_reason"] if video["hold"] else None,
                    "input_id": None, "prompt": None, "packet_waiting": False, "problem": None,
                }
                try:
                    request, input_hash = _request(conn, video, step, self._pipeline)
                except PacketError as e:
                    item["problem"] = str(e)
                else:
                    waiting = conn.execute(
                        "SELECT 1 FROM gemini_packets WHERE video_id = %s AND step = %s AND input_hash = %s "
                        "AND response IS NOT NULL AND consumed_at IS NULL", (video["id"], step, input_hash)).fetchone()
                    item |= {"input_id": input_hash[:INPUT_ID_CHARS], "prompt": build_prompt(request, input_hash),
                             "packet_waiting": bool(waiting)}
                found.append(item)
        return found

    def submit(self, video_id: UUID, step: str, text: str, *, actor: str = "owner") -> dict:
        if step not in STEP_STATES:
            raise PacketError(f"step must be one of {', '.join(STEP_STATES)}")
        with db.connect(self._db_url) as conn, conn.transaction():
            conn.execute("SELECT set_config('contentos.actor', %s, true)", (actor,))
            # The row lock keeps a worker from claiming the video while the input is being compared.
            video = conn.execute(
                "SELECT *, lease_owner IS NOT NULL AND lease_expires_at > now() AS busy FROM videos "
                "WHERE id = %s FOR UPDATE", (video_id,)).fetchone()
            if not video:
                raise PacketError("there is no such video", 404)
            if video["kind"] == NOT_FOR:
                raise PacketError("a Short cut from an episode takes no Gemini packet", 409)
            if video["state"] not in STEP_STATES[step]:
                raise PacketError(f"the video is in state {video['state']!r}; a {step} packet is only accepted in "
                                  f"{' or '.join(STEP_STATES[step])}", 409)
            if video["busy"]:
                raise PacketError("a worker is running this video's step right now; try again in a moment", 409)
            request, input_hash = _request(conn, video, step, self._pipeline)
            output = _parse(text, request, input_hash)
            _validate(output, request)
            stored = conn.execute(
                "INSERT INTO gemini_packets (topic_id, video_id, step, input_hash, prompt, response, received_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,now()) ON CONFLICT (topic_id, video_id, step, input_hash) DO UPDATE "
                "SET response = EXCLUDED.response, received_at = now() WHERE gemini_packets.consumed_at IS NULL",
                (video["topic_id"], video_id, step, input_hash, build_prompt(request, input_hash), Jsonb(output)))
            if stored.rowcount != 1:
                raise PacketError("a packet for this input was already used", 409)
            if step == "scene_script":
                store_accepted_script(conn, video_id, output)
            hold = _wake(conn, video)
        return {"video_id": str(video_id), "step": step, "input_id": input_hash[:INPUT_ID_CHARS], "hold_reason": hold}


def _wake(conn: psycopg.Connection, video: dict) -> str | None:
    """Without a key the step has been backing off, or is held once retries ran out. The packet ends both.

    Any other hold stays for its own button; the returned reason tells the person about it.
    """
    conn.execute("DELETE FROM job_steps WHERE video_id = %s AND step = %s", (video["id"], f"retry:{video['state']}"))
    if video["hold"] == "quality_floor" and (video["hold_reason"] or "").startswith(NO_PROVIDER_HOLD):
        conn.execute("UPDATE videos SET hold = NULL, hold_reason = NULL WHERE id = %s", (video["id"],))
        hold = None
    else:
        hold = video["hold_reason"] if video["hold"] else None
    conn.execute("UPDATE videos SET lease_owner = NULL, lease_expires_at = NULL WHERE id = %s", (video["id"],))
    return hold
