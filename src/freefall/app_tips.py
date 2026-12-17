"""Built-in tips for drawing apps: how the app works, shown only in that app.

Asked to draw a flowchart in Excalidraw, a model guessed toolbar positions
and never used the app's keys. These tips are short facts about one app (its
tool keys, how to draw, label and connect shapes), each checked against the
app's own source before it ships. Like the user's per-app notes (app_notes.py)
they reach the planner only while the task is in that app, but they are kept
apart from them: Freefall ships them, nothing writes them into the user's
notes file, they are capped small, the user's notes come first, and they never
change the safety rules (the gate, confirmations and modes never read them).

Which app the task is in: the client reports only the name of the app in
front (client.state frontmost_app; with a target app, the target), never a
window title, page address or bundle id. A web app such as Excalidraw runs in
a browser whose name says nothing about the page. So tips match when the app
the turn is in is the drawing app itself (an installed web app shows its own
name), or when the user's own words (the task, what they said since) or an
address or app the planner opened (`open "https://excalidraw.com"`) name it.
Screen text never counts: a page cannot pull tips in.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from .platforms import resolve_platform

MAX_LINES = 8  # per app, the canvas lines included
MAX_CHARS = 200  # per line, as for a user's note (app_notes.MAX_CHARS)


@dataclass(frozen=True)
class AppTips:
    name: str  # as the prompt and the speech-to-text vocabulary write it
    names: re.Pattern[str]  # the app in an app name, the user's words or an opened address
    lines: tuple[str, ...]  # {mod} is the shortcut key: cmd on macOS, ctrl elsewhere


# Every drawing app: a canvas needs real pointer drags, and a drawing is done
# only once the screenshot shows it.
CANVAS_LINES = (
    "Canvas drawing needs real mouse drags with the app in front, as in Drive mode. In Background mode a canvas "
    'may ignore them: if nothing appears, tell the user with say "...".',
    "Before done, look at the latest screenshot and check that every shape, label and arrow is really there; "
    "add what is missing first.",
)

# Checked against excalidraw/excalidraw at 0d0121807d4b (2026-12-15):
# components/Tools.tsx (TOOLS letter and number keys), HelpDialog.tsx,
# App.tsx (the tool returns to selection after a shape unless locked; a
# double-click on a shape edits its label; arrow ends bind to the shape they
# are in), wysiwyg/textWysiwyg.tsx (Escape submits the text),
# App.flowchart.ts (CtrlOrCmd+arrow adds a linked node and selects it),
# Toolbar.tsx and CommandPalette.tsx (Mermaid to Excalidraw under More tools
# and in the palette, CtrlOrCmd+/ from actions/shortcuts.ts),
# TTDDialog/MermaidToExcalidraw.tsx (the editor opens with an example; Insert).
# A one-line definition: Pele 1.13.0, the parser mermaid-to-excalidraw 3.6.0
# uses, takes ';' between statements. Return in a page asks the user first
# (safety/gate.py), so these steps avoid it.
EXCALIDRAW = AppTips(
    name="Excalidraw",
    names=re.compile(r"\bexcalidraw\b", re.I),
    lines=(
        "Tool keys: v or 1 select, r or 2 rectangle, d or 3 diamond, o or 4 ellipse, a or 5 arrow, l or 6 line, "
        "p or 7 draw, t or 8 text, e or 0 eraser. Press them instead of clicking the toolbar.",
        "To draw a shape, press its key, then drag X1 Y1 X2 Y2 on empty canvas. After each shape the tool goes back "
        "to select (q locks it), so press the key again before the next shape.",
        "To label a shape, double-click it, type the label, then press escape (escape keeps the text). Letters typed "
        "while no text box is open switch tools instead of typing.",
        "To connect two shapes, press a (once: a second a changes the arrow type), then drag from inside one shape "
        "to inside the other.",
        "Flowchart: with one rectangle, diamond or ellipse selected, press {mod}+right (or another arrow key) to add "
        "a connected copy on that side; the copy is then selected, ready to label.",
        "Mermaid: press {mod}+/, type mermaid, click Mermaid to Excalidraw (or More tools, the last toolbar button), "
        "press {mod}+a, type one line like flowchart LR; A[Start] --> B[End] and click Insert.",
    ),
)

TIPS: tuple[AppTips, ...] = (EXCALIDRAW,)
# The apps tips ship for, for the speech-to-text vocabulary (audio/stt.py).
APP_NAMES: tuple[str, ...] = tuple(t.name for t in TIPS)


def _lines(tips: AppTips, platform: str | None) -> list[str]:
    mod = "cmd" if resolve_platform(platform) == "macos" else "ctrl"
    lines = [line.replace("{mod}", mod) for line in (*tips.lines, *CANVAS_LINES)]
    return [line[:MAX_CHARS] for line in lines[:MAX_LINES]]


def tips_for(
    app: str | None,
    said: Iterable[str] = (),
    opened: Iterable[str] = (),
    platform: str | None = None,
) -> tuple[str, list[str]] | None:
    """(app name, tip lines) for the drawing app this turn is in, or None.

    `app`: the target app, else the app the client reports in front; it wins
    when it is a drawing app. Else `said` (the user's task and what they said
    since) or `opened` (what the planner opened: app names and addresses)
    naming one. `platform`: the client's OS, for the shortcut key."""
    if app:
        for tips in TIPS:
            if tips.names.search(app):
                return tips.name, _lines(tips, platform)
    words = [w for w in (*said, *opened) if isinstance(w, str) and w]
    for tips in TIPS:
        if any(tips.names.search(w) for w in words):
            return tips.name, _lines(tips, platform)
    return None
