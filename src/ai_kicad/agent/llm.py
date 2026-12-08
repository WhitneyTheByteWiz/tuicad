"""LLM planner: the DesignPlanner production backend.

Turns a plain-English intent into design operations by talking to an
OpenAI-compatible chat API, and repairs failed plans against DRC feedback.
The network call is a plain ``complete(messages) -> str`` function so tests
(and other providers) can substitute a deterministic one; the NVIDIA driver
is the shipped default.
"""

from __future__ import annotations

import json
import os
import urllib.request
from typing import Callable, Sequence

from ai_kicad.design.drc import DRCReport
from ai_kicad.design.ops import (
    AddNet,
    AddTrack,
    AddVia,
    DesignOp,
    PlaceComponent,
    Point,
    SetBoardOutline,
    UserIntent,
)

# Planner models, ordered by MEASURED speed-then-quality on this endpoint
# (streamed, one-shot plans of the flasher brief, 2026-12-07):
#   nemotron-3-ultra    33s  valid JSON, near-miss op vocabulary
#   nemotron-3-nano     11s  prose list, fails parse (kept: DRC-repair rounds
#                          are tightly scoped and it answers in seconds)
#   kimi-k3.1-pro      284s  wrong vocabulary entirely
#   step-5-preview     284s  valid dialect but slowest TTFB (~74s)
# The chain validates each answer (parse) before accepting it, so a fast-but-
# wrong model costs seconds, not the round. Each entry is (model, effort);
# effort is sent as the OpenAI-compatible reasoning_effort parameter (servers
# that do not know it ignore it).
EFFORT_MODELS: tuple[tuple[str, str], ...] = (
    ("nvidia/nemotron-3-ultra-550b-a55b", "high"),
    ("nvidia/nemotron-3-nano-omni-30b-a3b-reasoning", "high"),
    ("moonshotai/kimi-k3.1-pro", "high"),
    ("stepfun-ai/step-5-preview", "medium"),
)

# Model-spoken op names seen in the wild on this endpoint, mapped onto the
# canonical op schema. A near-miss vocabulary must not cost a whole round.
_OP_ALIASES = {
    "add_component": "place_component",
    "place": "place_component",
    "create_board": "set_board_outline",
    "set_board": "set_board_outline",
    "board_outline": "set_board_outline",
    "add_trace": "add_track",
    "route": "add_track",
    "trace": "add_track",
    "add_via": "add_via",
}
_FIELD_ALIASES = {
    "ref": "reference",
    "component": "reference",
    "id": "reference",
    "from": "start",
    "to": "end",
    "at": "position",
    "fp": "footprint",
    "part": "footprint",
}


CompleteFn = Callable[[list[dict]], str]

_SYSTEM = """You are the circuit-design brain of an AI PCB agent. Reply with
JSON only, no prose and no code fences, as {"ops": [...]}. Use EXACTLY these
op and field names:

  set_board_outline: origin[x,y] width height
  add_net: name (leading "/")
  place_component: reference value footprint("Lib:Name") position[x,y] pad_nets{"pad":"/net"}
  add_track: net start[x,y] end[x,y] layer("F.Cu"/"B.Cu")
  add_via: net position[x,y]

Worked example (this exact shape):
{"ops": [
  {"op": "set_board_outline", "origin": [0,0], "width": 40, "height": 30},
  {"op": "add_net", "name": "/VBUS"},
  {"op": "place_component", "reference": "U1", "value": "NE555",
   "footprint": "Timer:NE555P", "position": [20,15],
   "pad_nets": {"1": "/GND", "8": "/VBUS"}}
]}

Rules: declare every net with add_net before any track or pad references it;
give every component a footprint in Library:Name form and a position in mm
inside the outline; assign every pad's net in pad_nets; use canonical
topologies (USB-C power with 5.1k CC pulldowns; 555 astable R1/R2/C1; LED
channel output->series R->LED->GND; 100nF decoupling per power pin); compute
values from datasheet formulas.

Footprints must come from the installed KiCad 10 library set (a name from a
library that is not installed fails the plan). Known-good choices:
  resistors/caps/LEDs: Resistor_SMD:R_0805_2012Metric,
    Capacitor_SMD:C_0805_2012Metric, LED_SMD:LED_0805_2012Metric
  timer/op-amp DIP: Package_DIP:DIP-8_W7.62mm
  USB-C receptacle: Connector_USB:USB_C_Receptacle_GCT_USB4125-xx-x_6P_TopMnt_Horizontal
  headers: Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical
  mounting holes: MountingHole:MountingHole_3.2mm_M3
Only use another library if you are certain it is installed."""

_OP_BUILDERS = {
    "set_board_outline": lambda d: SetBoardOutline(
        origin=tuple(d["origin"]), width=float(d["width"]), height=float(d["height"])
    ),
    "add_net": lambda d: AddNet(name=d["name"]),
    "place_component": lambda d: PlaceComponent(
        reference=d["reference"],
        value=d["value"],
        footprint=d["footprint"],
        position=tuple(d["position"]),
        pad_nets=dict(d.get("pad_nets", {})),
    ),
    "add_track": lambda d: AddTrack(
        net=d["net"],
        start=tuple(d["start"]),
        end=tuple(d["end"]),
        layer=d.get("layer", "F.Cu"),
    ),
    "add_via": lambda d: AddVia(net=d["net"], position=tuple(d["position"])),
}


def _normalize(entry: dict) -> dict:
    """Canonicalize one planner-emitted op dict (opus and field aliases)."""
    normalized = dict(entry)
    for spoken in ("action", "operation", "kind", "type"):
        if spoken in normalized and "op" not in normalized:
            normalized["op"] = normalized.pop(spoken)
    if normalized.get("op") in _OP_ALIASES:
        normalized["op"] = _OP_ALIASES[normalized["op"]]
    for spoken, canonical in _FIELD_ALIASES.items():
        if spoken in normalized and canonical not in normalized:
            normalized[canonical] = normalized.pop(spoken)
    return normalized


def parse_ops(text: str) -> list[DesignOp]:
    """Parse a planner answer (JSON) into design operations."""
    # Models deviate in predictable ways (code fences, prose around the JSON),
    # so scan for the JSON object before parsing.
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("planner answer contains no JSON object")
    try:
        payload = json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise ValueError(f"planner answer is not JSON: {exc}") from exc
    ops = payload.get("ops")
    if not isinstance(ops, list) or not ops:
        raise ValueError("planner answer has no ops list")
    built: list[DesignOp] = []
    for entry in ops:
        if not isinstance(entry, dict):
            raise ValueError(f"op entry is not an object: {entry!r}")
        entry = _normalize(entry)
        kind = entry.get("op")
        if kind not in _OP_BUILDERS:
            raise ValueError(
                f"unknown op {kind!r}; entry keys: {sorted(entry)}"
            )
        built.append(_OP_BUILDERS[kind](entry))
    return built


class LLMPlanner:
    """Planner backed by a chat completion function."""

    def __init__(self, complete: CompleteFn) -> None:
        self._complete = complete
        self._messages: list[dict] = [{"role": "system", "content": _SYSTEM}]

    def plan(self, intent: UserIntent) -> Sequence[DesignOp]:
        self._messages.append({"role": "user", "content": intent.description})
        answer = self._complete(self._messages)
        ops = parse_ops(answer)
        self._messages.append({"role": "assistant", "content": answer})
        return ops

    def repair(
        self,
        intent: UserIntent,
        previous_ops: Sequence[DesignOp],
        report: DRCReport,
    ) -> Sequence[DesignOp]:
        """Re-plan with the DRC findings fed back verbatim."""
        findings = {
            "violations": list(report.violations),
            "unconnected_items": list(report.unconnected_items),
            "schematic_parity": list(report.schematic_parity),
        }
        self._messages.append(
            {
                "role": "user",
                "content": (
                    "Your plan was rejected by DRC. Fix the plan so every "
                    "section is empty. Findings JSON:\n"
                    + json.dumps(findings)
                    + "\nAnswer with the full corrected plan only."
                ),
            }
        )
        answer = self._complete(self._messages)
        ops = parse_ops(answer)
        self._messages.append({"role": "assistant", "content": answer})
        return ops


class LLMKeyError(RuntimeError):
    """Raised when the API key for the LLM driver is not configured."""


def _sse_content(raw: bytes) -> str:
    """Concatenate an OpenAI-compatible SSE stream into answer text.

    Reasoning channels (reasoning_content) are dropped - only the final
    message content is the planner answer. Servers that answer with a single
    non-SSE JSON body (no stream support) are handled too.
    """
    text = raw.decode("utf-8", "replace")
    if "data:" not in text.split("\n", 1)[0] and text.lstrip().startswith("{"):
        payload = json.loads(text)
        return payload["choices"][0]["message"]["content"]
    chunks: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if data == "[DONE]":
            break
        try:
            event = json.loads(data)
        except json.JSONDecodeError:
            continue
        for choice in event.get("choices", []):
            message = choice.get("message") or choice.get("delta") or {}
            content = message.get("content")
            if content:
                chunks.append(content)
    return "".join(chunks)


def nvidia_driver(
    model: str | None = None,
    api_key: str | None = None,
    base_url: str = "https://integrate.api.nvidia.com/v1",
    timeout: int = 120,
    max_tokens: int = 8192,
    effort: str | None = None,
) -> CompleteFn:
    """An OpenAI-compatible chat driver against NVIDIA's API endpoint.

    Streams the response: this endpoint answers reasoning models with a long
    silent reasoning phase (measured ~74s to first byte on step-5-preview),
    so a non-streaming request looks hung even when it is alive. The timeout
    is a per-read deadline, not a total one.
    """
    key = api_key or os.environ.get("NVIDIA_API_KEY")
    if not key:
        raise LLMKeyError(
            "NVIDIA_API_KEY is not set; export it (or pass api_key) to use "
            "the LLM planner"
        )
    model = model or os.environ.get("NVIDIA_MODEL", "stepfun-ai/step-5-preview")

    def complete(messages: list[dict]) -> str:
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0.2,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if effort:
            payload["reasoning_effort"] = effort
        request = urllib.request.Request(
            base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
        return _sse_content(raw)

    return complete

def nvidia_planner(
    models: tuple[tuple[str, str], ...] = EFFORT_MODELS,
    api_key: str | None = None,
    timeout: int = 120,
) -> LLMPlanner:
    """An LLMPlanner whose driver falls back through EFFORT_MODELS.

    The first model whose answer PARSES into valid ops wins - a fast model
    that answers with prose or a wrong op vocabulary fails the same way a
    slow model that 504s does, so the chain checks both. The rest of the
    chain exists because this endpoint intermittently 504s, times out, or
    speaks a dialect; a planner that cannot answer is worse than a slower
    answer.
    """

    def complete(messages: list[dict]) -> str:
        key = api_key or os.environ.get("NVIDIA_API_KEY")
        if not key:
            raise LLMKeyError(
                "NVIDIA_API_KEY is not set; export it (or pass api_key) to "
                "use the LLM planner"
            )
        last: Exception | None = None
        for model, effort in models:
            try:
                answer = nvidia_driver(
                    model=model, api_key=key, effort=effort, timeout=timeout
                )(messages)
                parse_ops(answer)  # a parse failure falls through too
                return answer
            except Exception as exc:  # try the next model in the chain
                last = exc
        raise RuntimeError(f"every planner model failed: {last}")

    return LLMPlanner(complete)


__all__ = [
    "EFFORT_MODELS",
    "LLMKeyError",
    "LLMPlanner",
    "nvidia_driver",
    "nvidia_planner",
    "parse_ops",
]

