"""Google Gemini Computer Use provider (`streamGenerateContent` SSE over httpx).

Calls a Gemini computer-use model (default `gemini-4-neon`) with the native
`computerUse` tool enabled for `ENVIRONMENT_DESKTOP`, maps the model's
normalized 0-999 grid coordinates into screenshot pixel space, and streams
Freefall line commands as each action arrives.

Unknown or unsupported actions (and blocked/unconfirmed safety decisions)
become `say "..."` lines and are never silently dropped.

Text the model writes also becomes `say` lines, and text never runs. When
the model plans a task (not in Guide) the brain tells it so: it adds
`planner_note` (FUNCTIONS_ONLY_NOTE) after Freefall's own system prompt,
which asks text models for command lines. A reply that calls no
function and whose text writes actions out (Freefall command lines, "I will
click ...") sets `actions_as_text`: the brain does not speak that text, tells
the model to act through its functions, and fails the task if the next reply
writes text again instead of acting (brain/loop.py).
"""

from __future__ import annotations

import math
import re
import sys
from typing import Any, AsyncIterator, Mapping, Sequence

from ..act.keys import normalize_key
from ..commands import MAX_TYPE_CHARS, MAX_WAIT_MS, VERB_ALIASES, Command, parse_line
from ._http import sse_json
from .gemini import output_budget
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from .gemini import _drop_thinking_for_retry, default_thinking

DEFAULT_MODEL = "gemini-4-neon"
DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
DEFAULT_ENVIRONMENT = "ENVIRONMENT_DESKTOP"
GRID_SIZE = 1000
DEFAULT_SCROLL_MAGNITUDE = 300

# Extra key aliases emitted by Gemini Computer Use (X11 / Playwright / W3C names)
# mapped into canonical `freefall.act.keys` names.
_GEMINI_KEY_ALIASES: dict[str, str] = {
    "control_l": "control",
    "control_r": "rightcontrol",
    "ctrl_l": "control",
    "ctrl_r": "rightcontrol",
    "shift_l": "shift",
    "shift_r": "rightshift",
    "alt_l": "option",
    "alt_r": "rightoption",
    "option_l": "option",
    "option_r": "rightoption",
    "super_l": "cmd",
    "super_r": "rightcmd",
    "meta_l": "cmd",
    "meta_r": "rightcmd",
    "command_l": "cmd",
    "command_r": "rightcmd",
    "caps_lock": "capslock",
    "arrow_left": "left",
    "arrow_right": "right",
    "arrow_up": "up",
    "arrow_down": "down",
    "kp_enter": "return",
    "linefeed": "return",
    "prior": "pageup",
    "next": "pagedown",
    "bracketleft": "[",
    "bracketright": "]",
    "apostrophe": "'",
    "grave": "`",
    "audio_raise_volume": "volumeup",
    "audio_lower_volume": "volumedown",
    "audio_mute": "mute",
}


def quote_arg(text: str) -> str:
    """Encode text as a double-quoted single-line argument for `commands.py`."""
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def format_say(text: str) -> str:
    cleaned = " ".join(text.strip().split())
    return f"say {quote_arg(cleaned or 'action noted')}"


# What the brain adds to its system prompt when this model plans a task
# (`planner_note`, not in Guide). Freefall's prompt asks a text model to reply
# with command lines; a computer-use model acts through its functions, and
# text it writes is only shown to the user (see imitates_actions). The
# provider itself never adds it: the Live grounder asks for one click line.
FUNCTIONS_ONLY_NOTE = (
    "You are a computer-use model. Act only by calling your computer-use functions; Freefall turns each "
    "call into its command line. Where these instructions say to reply with command lines, call the "
    "matching functions instead. Never write a command or an action as text: text never runs, it is only "
    "shown to the user. Write text only to ask the user a question or, once the task is complete, to give "
    "the final answer."
)


# Freefall lines that only talk to the user or keep notes. Written as text
# they are a question or a final answer, not an action left undone.
_TALK_VERBS = {"say", "done", "note", "task", "answer"}
# Text that speaks to the user: a handover ("I am waiting for you to scan the
# QR code", "Vou esperar você fazer login"), a request for confirmation ("I
# will send it once you confirm") or an answer. A reply with any of it is never
# taken for actions written as text. Quoted text (what a type line would type,
# a message the model read out) is left out before this is checked.
_ADDRESSES_USER = re.compile(
    r"\b(?:you|your|yours|você|voce|vocês|voces|seu|sua|seus|suas|please|por favor|"
    r"confirm\w*|log(?:ged)?[ -]?in|logar|qr)\b",
    re.I,
)
# Prose that announces an action instead of making it, in English and
# Portuguese: "I will click Send", "Let me type the address", "I'm typing",
# "Vou clicar no contato". Waiting is left out: waiting is how a model hands
# over to the user.
_ANNOUNCES_ACTION = re.compile(
    r"\b(?:i(?:'ll| will| am going to|'m going to| am about to|'m about to)|let me|let's|now i'll|now i will)\s+"
    r"(?:now\s+|then\s+|first\s+|next\s+|go ahead and\s+)?"
    r"(?:double-click|right-click|click|tap|type|enter|press|hit|open|launch|scroll|select|choose|navigate|"
    r"go to|search|drag|switch to|focus|send|fill|submit|close)\b"
    r"|\b(?:i'm|i am)\s+(?:now\s+)?"
    r"(?:clicking|tapping|typing|entering|pressing|hitting|opening|launching|scrolling|selecting|choosing|"
    r"navigating|searching|dragging|switching|focusing|sending|filling|submitting|closing)\b"
    r"|\b(?:vou|irei|vamos|deixe-me|deixa eu)\s+(?:agora\s+|primeiro\s+|então\s+)?"
    r"(?:clicar|digitar|escrever|pressionar|apertar|teclar|abrir|rolar|selecionar|escolher|navegar|ir para|"
    r"acessar|buscar|pesquisar|procurar|arrastar|enviar|mandar|tocar|fechar|preencher)\b"
    r"|\bestou\s+(?:agora\s+)?"
    r"(?:clicando|digitando|escrevendo|pressionando|abrindo|rolando|selecionando|navegando|acessando|"
    r"pesquisando|enviando)\b",
    re.I,
)
# Someone else's words: a sentence with a reporting verb ("Vamos acessar o
# site amanhã, disse o Carlos", "A Ana escreveu ...") reports speech; it
# announces nothing.
_REPORT_VERBS = re.compile(
    r"\b(?:diz|disse|dizia|dizendo|escreveu|escreve|respondeu|responde|perguntou|falou|contou|avisou|"
    r"says|said|saying|wrote|writes|replied|replies|asked|told)\b",
    re.I,
)
# A colon or a spaced dash introduces someone's words ("Ana: vou mandar ...",
# "Carlos — I'll open at 9") unless the text before it announces an action
# itself ("Vou digitar: oi Ana").
_REPORT_MARK = re.compile(r":|\s[\u2014\u2013]\s")
# A first sentence that is only this ("Ok.", "Certo!") is skipped: the next
# one says what the model is about to do.
_INTERJECTION = re.compile(
    r"(?:ok|okay|certo|claro|entendido|beleza|perfeito|tudo bem|sure|alright|all right|got it)[\s.!,]*",
    re.I,
)
_QUOTED = re.compile(r'"(?:[^"\\\n]|\\.)*"')
# Quoted spans in prose: double quotes (straight ones after normalising),
# single quotes (an apostrophe inside, as in 'I'll', does not end the span),
# and «guillemets».
_QUOTED_PROSE = re.compile(
    r'"[^"\n]*"'
    "|(?<!\\w)'(?:[^'\\n]|'(?=\\w))*'(?!\\w)"
    "|\u2018(?:[^\u2019\\n]|\u2019(?=\\w))*\u2019(?!\\w)"
    "|\u00ab[^\u00bb\\n]*\u00bb"
)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n")
_FENCE = re.compile(r"\s*```\w*\s*$")
# A rejected line with more words than this is a sentence, not a command
# with a slip in it ("click 500", "scroll down").
_MAX_SLIP_WORDS = 6


def _line_kind(line: str) -> str | None:
    """What a text line is: "action" when it parses as a Freefall action line
    (`press return`), "slip" when it reads as one with a slip in it
    (`click 500`), "talk" for a `say`/`done`/`note` line, and None for
    anything else: prose, a heading, a question or a step for the user
    ("Press Enter to send")."""
    parsed = parse_line(line)
    if parsed is None:
        return None
    raw = parsed.raw.strip()
    # Command lines are written in lower case. A capitalised line is a
    # sentence or a step for the user to follow ("Press Enter to send",
    # "1. Press Command + Space"), even when it parses.
    if not raw[:1].islower():
        return None
    bare = _QUOTED.sub('""', raw)  # what a type or say line quotes is not read
    first, _, rest = bare.partition(" ")
    verb = parsed.verb if isinstance(parsed, Command) else first.lower()
    if VERB_ALIASES.get(verb, verb) in _TALK_VERBS:
        return "talk" if isinstance(parsed, Command) else None
    if isinstance(parsed, Command):
        return "action"
    # A rejected line counts only when it reads as a command with a slip in
    # it: short, with no ':' or ',' after its first word ("press release:
    # Apple announced ...", "hold on, the page is loading" are sentences).
    return "slip" if len(bare.split()) <= _MAX_SLIP_WORDS and not any(c in rest for c in ":,") else None


def _strip_quoted(text: str) -> str:
    return _QUOTED_PROSE.sub('""', text)


def imitates_actions(text: str) -> bool:
    """True when the text of a reply that called no function writes actions
    out instead of making them:

    - every line reads as a Freefall command line (`press return`,
      `type "..."`, a `done` line) and at least one is an action, or one
      opening line ("Ok, vou fazer assim:") comes before lines that all
      parse as commands; a reply with more prose, a question or a list with
      slips in it beside its lines is an answer;
    - or, when it asks the user nothing, its first sentence (after an "Ok."
      or a "Certo!") announces an action ("I will click ...", "Vou clicar
      ..."), outside quotes and reported speech.

    Anything said to the user (a question, a handover, a request for
    confirmation) and a final answer are False."""
    text = text.replace("\u201c", '"').replace("\u201d", '"')
    unquoted = _strip_quoted(text).replace("\u2019", "'")
    if _ADDRESSES_USER.search(unquoted):
        return False
    lines = [line for line in text.splitlines() if line.strip() and not _FENCE.match(line)]
    kinds = [_line_kind(line) for line in lines]
    if kinds and None not in kinds and ("action" in kinds or "slip" in kinds):
        return True
    if (
        len(kinds) > 1
        and kinds[0] is None
        and "?" not in _strip_quoted(lines[0])
        and all(k in ("action", "talk") for k in kinds[1:])
        and "action" in kinds[1:]
    ):
        return True
    if "?" in unquoted:
        return False
    return _announces_action(unquoted)


def _announces_action(unquoted: str) -> bool:
    """The first sentence (after interjections) announces an action, and is
    not someone else's words."""
    sentences = [part for part in _SENTENCE_END.split(unquoted.strip()) if part.strip()]
    while sentences and _INTERJECTION.fullmatch(sentences[0].strip()):
        sentences.pop(0)
    if not sentences or _REPORT_VERBS.search(sentences[0]):
        return False
    head = _REPORT_MARK.split(sentences[0], maxsplit=1)[0]
    return _ANNOUNCES_ACTION.search(head) is not None


def denormalize_coord(value: int | float, size: int) -> int:
    """Map a normalized 0-999 coordinate to `[0, size - 1]` screenshot pixels."""
    if size <= 0:
        raise ValueError(f"screenshot dimension must be positive, got {size}")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"invalid coordinate: {value!r}")
    clamped = max(0.0, min(float(GRID_SIZE - 1), float(value)))
    px = int((clamped / float(GRID_SIZE)) * size)
    return max(0, min(size - 1, px))


def denormalize_point(x: int | float, y: int | float, width: int, height: int) -> tuple[int, int]:
    """Map a normalized `(x, y)` pair on the 0-999 grid to screenshot pixels."""
    return denormalize_coord(x, width), denormalize_coord(y, height)


def denormalize_magnitude(magnitude: int | float, axis_size: int) -> int:
    """Map a 0-999 scroll magnitude into positive screenshot pixels."""
    if axis_size <= 0:
        raise ValueError(f"axis dimension must be positive, got {axis_size}")
    if isinstance(magnitude, bool) or not isinstance(magnitude, (int, float)) or not math.isfinite(magnitude):
        raise ValueError(f"invalid scroll magnitude: {magnitude!r}")
    clamped = max(0.0, min(float(GRID_SIZE), abs(float(magnitude))))
    return max(1, int(round((clamped / float(GRID_SIZE)) * axis_size)))


def normalize_gemini_key(raw: str) -> str | None:
    """Normalize a Gemini Computer Use key name to `freefall.act.keys`."""
    if not isinstance(raw, str):
        return None
    if raw == " ":
        return "space"
    token = raw.strip().lower()
    if not token:
        return None
    if token == "delete":
        # X11 / Playwright `Delete` is forward delete; macOS Backspace is `BackSpace`.
        return "forwarddelete"
    token = _GEMINI_KEY_ALIASES.get(token, token)
    key = normalize_key(token)
    # The adapter emits a command line that the parser will normalize again.
    return "backspace" if sys.platform == "win32" and key == "delete" else key


def _extract_xy(
    args: Mapping[str, Any], width: int, height: int, x_key: str = "x", y_key: str = "y"
) -> tuple[int, int] | None:
    if x_key not in args or y_key not in args:
        return None
    try:
        return denormalize_point(args[x_key], args[y_key], width, height)
    except ValueError:
        return None


def _unsupported_say(name: str, args: Mapping[str, Any], detail: str = "") -> str:
    bits: list[str] = [f"Unsupported Gemini action {name}"]
    if detail:
        bits.append(detail)
    intent = args.get("intent")
    if isinstance(intent, str) and intent.strip():
        bits.append(f"intent: {intent.strip()}")
    return format_say("; ".join(bits))


def action_to_lines(
    name: str,
    args: Mapping[str, Any] | None,
    *,
    width: int,
    height: int,
    require_confirmation_blocks: bool = True,
) -> list[str]:
    """Convert one Gemini Computer Use function call into Freefall command lines.

    Every returned line conforms to the command grammar and parses
    cleanly with `freefall.commands.parse_line(..., width=width, height=height)`.
    """
    action = (name or "").strip().lower()
    data: Mapping[str, Any] = args if isinstance(args, Mapping) else {}

    # Honor Gemini Computer Use safety decisions before emitting any action.
    safety = data.get("safety_decision")
    if isinstance(safety, Mapping):
        decision = str(safety.get("decision", "")).strip().lower()
        explanation = str(safety.get("explanation") or "").strip()
        if decision == "blocked":
            msg = f"Blocked action {action}: {explanation}" if explanation else f"Blocked action {action}"
            return [format_say(msg)]
        if decision == "require_confirmation" and require_confirmation_blocks:
            msg = (
                f"Confirmation required for {action}: {explanation}"
                if explanation
                else f"Confirmation required for {action}"
            )
            return [format_say(msg)]

    if action in {"click", "click_at"}:
        pt = _extract_xy(data, width, height)
        if pt is None:
            return [_unsupported_say(action, data, "missing or invalid x/y")]
        return [f"click {pt[0]} {pt[1]}"]

    if action == "double_click":
        pt = _extract_xy(data, width, height)
        if pt is None:
            return [_unsupported_say(action, data, "missing or invalid x/y")]
        return [f"double {pt[0]} {pt[1]}"]

    if action == "triple_click":
        pt = _extract_xy(data, width, height)
        if pt is None:
            return [_unsupported_say(action, data, "missing or invalid x/y")]
        return [f"click {pt[0]} {pt[1]} left x3"]

    if action == "right_click":
        pt = _extract_xy(data, width, height)
        if pt is None:
            return [_unsupported_say(action, data, "missing or invalid x/y")]
        return [f"click {pt[0]} {pt[1]} right"]

    if action == "middle_click":
        pt = _extract_xy(data, width, height)
        if pt is None:
            return [_unsupported_say(action, data, "missing or invalid x/y")]
        return [f"click {pt[0]} {pt[1]} middle"]

    if action in {"move", "hover_at"}:
        pt = _extract_xy(data, width, height)
        if pt is None:
            return [_unsupported_say(action, data, "missing or invalid x/y")]
        return [f"move {pt[0]} {pt[1]}"]

    if action == "drag_and_drop":
        start = _extract_xy(data, width, height, "start_x", "start_y")
        if start is None:
            start = _extract_xy(data, width, height, "x", "y")
        end = _extract_xy(data, width, height, "end_x", "end_y")
        if end is None:
            end = _extract_xy(data, width, height, "destination_x", "destination_y")
        if start is None or end is None:
            return [_unsupported_say(action, data, "missing or invalid drag coordinates")]
        return [f"drag {start[0]} {start[1]} {end[0]} {end[1]}"]

    if action in {"scroll", "scroll_at", "scroll_document"}:
        if action == "scroll_document" and "x" not in data and "y" not in data:
            pt = denormalize_point(500, 500, width, height)
        else:
            pt = _extract_xy(data, width, height)
            if pt is None:
                pt = denormalize_point(500, 500, width, height)
        direction = str(data.get("direction", "down")).strip().lower()
        raw_mag = data.get("magnitude_in_pixels", data.get("magnitude", DEFAULT_SCROLL_MAGNITUDE))
        try:
            if direction == "down":
                dx, dy = 0, denormalize_magnitude(raw_mag, height)
            elif direction == "up":
                dx, dy = 0, -denormalize_magnitude(raw_mag, height)
            elif direction == "right":
                dx, dy = denormalize_magnitude(raw_mag, width), 0
            elif direction == "left":
                dx, dy = -denormalize_magnitude(raw_mag, width), 0
            else:
                return [_unsupported_say(action, data, f"unknown scroll direction {direction!r}")]
        except ValueError as exc:
            return [_unsupported_say(action, data, str(exc))]
        return [f"scroll {pt[0]} {pt[1]} {dx} {dy}"]

    if action in {"type", "type_text_at"}:
        lines: list[str] = []
        if "x" in data and "y" in data:
            pt = _extract_xy(data, width, height)
            if pt is None:
                return [_unsupported_say(action, data, "invalid x/y for type")]
            lines.append(f"click {pt[0]} {pt[1]}")
        if data.get("clear_before_typing"):
            lines.append("press ctrl+a" if sys.platform == "win32" else "press cmd+a")
            lines.append("press delete")
        text = data.get("text")
        if isinstance(text, str) and text:
            for idx in range(0, len(text), MAX_TYPE_CHARS):
                lines.append(f"type {quote_arg(text[idx : idx + MAX_TYPE_CHARS])}")
        if data.get("press_enter"):
            lines.append("press return")
        if not lines:
            return [_unsupported_say(action, data, "empty type text")]
        return lines

    if action == "press_key":
        raw_key = data.get("key")
        norm = normalize_gemini_key(raw_key) if isinstance(raw_key, str) else None
        if norm is None:
            return [_unsupported_say(action, data, f"unknown key {raw_key!r}")]
        return [f"press {norm}"]

    if action in {"hotkey", "key_combination"}:
        raw_keys = data.get("keys")
        if isinstance(raw_keys, str):
            parts = [p for p in raw_keys.split("+") if p]
        elif isinstance(raw_keys, list):
            parts = [str(p) for p in raw_keys]
        else:
            parts = []
        if not parts:
            return [_unsupported_say(action, data, "missing keys")]
        normalized: list[str] = []
        for p in parts:
            norm = normalize_gemini_key(p)
            if norm is None:
                return [_unsupported_say(action, data, f"unknown key {p!r} in {raw_keys!r}")]
            normalized.append(norm)
        return [f"press {'+'.join(normalized)}"]

    if action == "key_down":
        raw_key = data.get("key")
        norm = normalize_gemini_key(raw_key) if isinstance(raw_key, str) else None
        if norm is None:
            return [_unsupported_say(action, data, f"unknown key {raw_key!r}")]
        return [f"hold {norm}"]

    if action == "key_up":
        raw_key = data.get("key")
        norm = normalize_gemini_key(raw_key) if isinstance(raw_key, str) else None
        if norm is None:
            return [_unsupported_say(action, data, f"unknown key {raw_key!r}")]
        return [f"release {norm}"]

    if action in {"wait", "wait_5_seconds"}:
        raw_sec = 5 if action == "wait_5_seconds" else data.get("seconds", 1)
        if isinstance(raw_sec, bool) or not isinstance(raw_sec, (int, float)) or not math.isfinite(raw_sec):
            return [_unsupported_say(action, data, f"invalid seconds {raw_sec!r}")]
        ms = max(0, min(MAX_WAIT_MS, int(round(float(raw_sec) * 1000.0))))
        return [f"wait {ms}"]

    if action in {"mouse_down", "mouse_up"}:
        # Map onto `hold mouse` / `release mouse`, moving first when Gemini gives a point
        # (a move while the button is held becomes a drag in the executor).
        button = str(data.get("button", "left")).strip().lower()
        if button not in {"left", "right", "middle"}:
            button = "left"
        lines = []
        if "x" in data or "y" in data:
            pt = _extract_xy(data, width, height)
            if pt is None:
                return [_unsupported_say(action, data, "invalid x/y")]
            lines.append(f"move {pt[0]} {pt[1]}")
        lines.append(f"hold mouse {button}" if action == "mouse_down" else "release mouse")
        return lines

    # Known Gemini actions without a direct command grammar equivalent, plus any unknown action:
    # always produce a `say` line so nothing is silently dropped.
    detail_parts: list[str] = []
    if action == "long_press":
        pt = _extract_xy(data, width, height)
        if pt is not None:
            detail_parts.append(f"at ({pt[0]}, {pt[1]})")
    elif action == "navigate" and isinstance(data.get("url"), str):
        detail_parts.append(f"url={data['url']}")
    elif action == "open_app" and isinstance(data.get("app_name"), str):
        detail_parts.append(f"app={data['app_name']}")
    return [_unsupported_say(action or "unknown", data, ", ".join(detail_parts))]


def build_payload(
    messages: list[Message],
    images: Sequence[Frame],
    *,
    tools: Sequence[ToolSpec] = (),
    max_tokens: int = 800,
    environment: str = DEFAULT_ENVIRONMENT,
    excluded_predefined_functions: Sequence[str] = (),
    enable_prompt_injection_detection: bool | None = None,
    thinking_level: str | None = None,
) -> dict[str, Any]:
    """Build a `streamGenerateContent` request body with the `computerUse` tool."""
    system_parts = [m.content for m in messages if m.role == "system" and m.content]
    contents: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "system":
            continue
        role = "model" if m.role == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m.content}]})

    if images:
        if not contents or contents[-1]["role"] != "user":
            contents.append({"role": "user", "parts": []})
        image_parts = [{"inlineData": {"mimeType": f.mime, "data": f.b64()}} for f in images]
        contents[-1]["parts"] = image_parts + contents[-1]["parts"]

    if not contents:
        contents.append({"role": "user", "parts": [{"text": "Inspect the screen and choose the next action."}]})

    cu_cfg: dict[str, Any] = {"environment": environment}
    if excluded_predefined_functions:
        cu_cfg["excludedPredefinedFunctions"] = list(excluded_predefined_functions)
    if enable_prompt_injection_detection is not None:
        cu_cfg["enablePromptInjectionDetection"] = bool(enable_prompt_injection_detection)

    request_tools: list[dict[str, Any]] = [{"computerUse": cu_cfg}]
    if tools:
        decls = [
            {
                "name": t.name,
                "description": t.description,
                **({"parameters": t.parameters} if t.parameters else {}),
            }
            for t in tools
        ]
        request_tools.append({"functionDeclarations": decls})

    # Thinking counts against maxOutputTokens (providers/gemini.output_budget).
    level = {"thinkingLevel": thinking_level} if thinking_level else None
    gen_cfg: dict[str, Any] = {"maxOutputTokens": output_budget(max_tokens, level)}
    if thinking_level:
        gen_cfg["thinkingConfig"] = {"thinkingLevel": thinking_level}

    payload: dict[str, Any] = {
        "contents": contents,
        "tools": request_tools,
        "generationConfig": gen_cfg,
    }
    if system_parts:
        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
    return payload


class GeminiComputerUseProvider:
    """Provider that drives a Gemini Computer Use model and emits command lines."""

    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"  # denormalizes the 0-999 grid itself before emitting lines
    planner_note = FUNCTIONS_ONLY_NOTE  # added by the brain to a planner's system prompt (not in Guide)

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        api_key: str | None = None,
        base_url: str = DEFAULT_BASE_URL,
        *,
        environment: str = DEFAULT_ENVIRONMENT,
        default_width: int = 1280,
        default_height: int = 800,
        excluded_predefined_functions: Sequence[str] = (),
        enable_prompt_injection_detection: bool | None = None,
        thinking_level: str | None = "auto",
        require_confirmation_blocks: bool = True,
    ) -> None:
        self.model = (model or DEFAULT_MODEL).removeprefix("models/")
        self.name = f"gemini-computer-use:{self.model}"
        self._key = api_key
        self.base_url = (base_url or DEFAULT_BASE_URL).rstrip("/")
        self.environment = environment
        self.default_width = default_width
        self.default_height = default_height
        self.excluded_predefined_functions = tuple(excluded_predefined_functions)
        self.enable_prompt_injection_detection = enable_prompt_injection_detection
        if thinking_level == "auto":
            default = default_thinking(self.model)
            self.thinking_level: str | None = default.get("thinkingLevel") if default else None
        else:
            self.thinking_level = thinking_level
        self.require_confirmation_blocks = require_confirmation_blocks
        self.timing = StreamTiming()
        # Set by each stream(): the reply called no function and its text
        # wrote actions out (imitates_actions), so nothing it described ran.
        self.actions_as_text = False

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self._key:
            raise ProviderError("no Gemini API key (set GEMINI_API_KEY)")

        width = images[-1].width if images else self.default_width
        height = images[-1].height if images else self.default_height
        url = f"{self.base_url}/models/{self.model}:streamGenerateContent?alt=sse"
        headers = {"x-goog-api-key": self._key, "content-type": "application/json"}

        self.timing = StreamTiming()
        self.actions_as_text = False
        payload = build_payload(
            messages,
            images,
            tools=tools,
            max_tokens=max_tokens,
            environment=self.environment,
            excluded_predefined_functions=self.excluded_predefined_functions,
            enable_prompt_injection_detection=self.enable_prompt_injection_detection,
            thinking_level=self.thinking_level,
        )
        retried = False
        while True:
            text_buffer: list[str] = []
            text_lines: list[str] = []  # this attempt's text, one entry per say line
            called = False  # this attempt made a function call
            yielded = False

            # This attempt's buffers, bound here: each retry gets new ones.
            def flush_text_buffer(buf: list[str] = text_buffer, said: list[str] = text_lines) -> str | None:
                if not buf:
                    return None
                combined = "".join(buf).strip()
                buf.clear()
                if not combined:
                    return None
                said.append(combined)
                return format_say(combined) + "\n"

            try:
                async for event in sse_json(
                    url,
                    headers=headers,
                    payload=payload,
                    timing=self.timing,
                    base_url=self.base_url,
                    model_spec=self.name,
                ):
                    if "error" in event:
                        status = event["error"].get("status") or event["error"].get("code") or "unknown"
                        raise ProviderError(f"Gemini Computer Use error: {status}")

                    usage = event.get("usageMetadata")
                    if isinstance(usage, Mapping):
                        if usage.get("promptTokenCount") is not None:
                            self.timing.input_tokens = usage.get("promptTokenCount")
                        if usage.get("candidatesTokenCount") is not None:
                            self.timing.output_tokens = usage.get("candidatesTokenCount")

                    for cand in event.get("candidates", ()):
                        parts = cand.get("content", {}).get("parts", ())
                        for part in parts:
                            if part.get("thought"):
                                continue
                            fc = part.get("functionCall") or part.get("function_call")
                            if isinstance(fc, Mapping):
                                called = True
                                pending = flush_text_buffer()
                                if pending is not None:
                                    self.timing.mark_token()
                                    yielded = True
                                    yield pending
                                lines = action_to_lines(
                                    str(fc.get("name", "")),
                                    fc.get("args"),
                                    width=width,
                                    height=height,
                                    require_confirmation_blocks=self.require_confirmation_blocks,
                                )
                                for line in lines:
                                    self.timing.mark_token()
                                    yielded = True
                                    yield line + "\n"
                                continue
                            text = part.get("text")
                            if not isinstance(text, str) or not text:
                                continue
                            if "\n" not in text:
                                text_buffer.append(text)
                                continue
                            # A single part may finish one line and begin the next.
                            for fragment in text.splitlines(keepends=True):
                                text_buffer.append(fragment)
                                if fragment.endswith("\n"):
                                    pending = flush_text_buffer()
                                    if pending is not None:
                                        self.timing.mark_token()
                                        yielded = True
                                        yield pending
            except ProviderError as exc:
                if not yielded and _drop_thinking_for_retry(payload, exc):
                    retried = True
                    self.timing = StreamTiming()
                    continue
                raise

            pending = flush_text_buffer()
            if pending is not None:
                self.timing.mark_token()
                yielded = True
                yield pending
            self.actions_as_text = not called and imitates_actions("\n".join(text_lines))
            if retried and yielded:
                self.thinking_level = None
            self.timing.mark_done()
            return


def create(model: str, config: Any) -> GeminiComputerUseProvider:
    return GeminiComputerUseProvider(
        model=model or DEFAULT_MODEL,
        api_key=config.api_key("gemini"),
        base_url=config.base_url("gemini") or DEFAULT_BASE_URL,
    )
