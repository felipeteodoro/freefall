"""Built-in drawing-app tips (app_tips.py): they reach the model only while
the task is in that app, fit the run's mode, stay capped, use the client's
shortcut key, sit apart from the user's per-app notes and never touch them,
and never weaken safety."""

import asyncio
import json
import re

import pytest

from freefall.app_notes import AppNotes
from freefall.app_tips import ACT_LINES, LIVE_LINES, MAX_CHARS, MAX_LINES, TIPS, tips_for
from freefall.brain.prompt import build_context
from freefall.platforms import PLATFORMS
from freefall.types import Frame

import brain_host
from test_brain import make

HEAD = "Freefall's tips for Excalidraw"


def context_with(app_tips, app_notes=None):
    frame = Frame(b"\xff\xd8jpeg", 1280, 800, 0.0)
    return build_context(
        task="draw",
        frame=frame,
        turn=1,
        max_turns=3,
        held="none",
        confirmed=[],
        feedback=[],
        app_notes=app_notes,
        app_tips=app_tips,
    )


# ---------------------------------------------------------------- matching
@pytest.mark.parametrize(
    ("app", "said", "opened"),
    [
        ("Excalidraw", [], []),  # an installed web app shows its own name
        ("Google Chrome", ["Now draw in Excalidraw"], []),  # the user's words name it
        ("Safari", ["make a flowchart"], ["https://excalidraw.com/"]),  # the planner opened it
        (None, ["desenhe um fluxo no excalidraw"], []),  # any language, any case
        ("Arc", ["draw a box", "no, in Excalidraw please"], []),  # said after the task
    ],
)
def test_tips_match_the_app_the_task_is_in(app, said, opened):
    name, lines = tips_for(app, said=said, opened=opened, platform="macos")
    assert name == "Excalidraw" and any("r or 2 rectangle" in line for line in lines)


@pytest.mark.parametrize(
    ("app", "said", "opened"),
    [
        ("Mail", ["reply to Anna"], []),
        ("Google Chrome", ["draw a flowchart"], ["https://example.com/"]),  # a canvas, but not Excalidraw
        ("Notes", ["Nature draw in Scarlet draw."], []),  # what the speech-to-text heard
        ("Mail", ["email Bob the Excalidraw link"], []),  # another known app: the words do not count
        ("Microsoft Word", [], ["https://excalidraw.com/"]),
        (None, ["open notexcalidraws"], []),  # a word, not a substring
        (None, [], []),
    ],
)
def test_no_tips_outside_the_app(app, said, opened):
    assert tips_for(app, said=said, opened=opened, platform="macos") is None


def test_non_text_inputs_are_ignored():
    assert tips_for(None, said=[None, "", 3], opened=[None], platform="macos") is None


# ------------------------------------------------------------------- caps
@pytest.mark.parametrize("platform", sorted(PLATFORMS))
def test_every_shipped_tip_set_is_within_the_caps_on_every_platform(platform):
    for tips in TIPS:
        assert len(tips.lines) + len(ACT_LINES) + len(LIVE_LINES) <= MAX_LINES, tips.name  # nothing cut silently
        _, lines = tips_for(tips.name, platform=platform)
        assert 0 < len(lines) <= MAX_LINES
        assert all(0 < len(line) <= MAX_CHARS and line.isprintable() for line in lines)
        assert sum(map(len, lines)) <= 1500  # a few hundred tokens at most
        assert not any("{" in line and "}" in line for line in lines)  # every placeholder filled


def test_the_shortcut_key_follows_the_clients_platform():
    _, mac = tips_for("Excalidraw", platform="macos")
    _, win = tips_for("Excalidraw", platform="windows")
    _, linux = tips_for("Excalidraw", platform="linux")
    assert any("cmd+right" in line for line in mac) and not any("ctrl+" in line for line in mac)
    # On Windows and Linux `cmd` is the Windows or Super key, never a shortcut key.
    for lines in (win, linux):
        assert any("ctrl+right" in line for line in lines) and not any("cmd+" in line for line in lines)


def test_tips_never_ask_for_return_and_never_touch_safety():
    # Return in a web page asks the user first (safety/gate.py), so no step
    # relies on it; and no tip talks about confirmations or the safety rules.
    for tips in TIPS:
        for line in (*tips.lines, *ACT_LINES, *LIVE_LINES):
            low = line.lower()
            assert not re.search(r"\b(return|enter)\b", low), line
            assert not re.search(r"confirm|safety|without asking|permission", low), line


# ----------------------------------------------------------------- prompt
def test_context_lists_tips_under_their_own_head_after_the_users_notes():
    ctx = context_with(tips_for("Excalidraw", platform="macos"), app_notes=("Excalidraw", ["Use blue for boxes"]))
    lines = ctx.splitlines()
    notes = next(i for i, line in enumerate(lines) if line.startswith("The user's notes for Excalidraw"))
    head = next(i for i, line in enumerate(lines) if line.startswith(HEAD))
    assert notes < head  # the user's own notes come first
    assert lines[notes + 1] == "- Use blue for boxes"
    assert "the user's notes come first" in lines[head] and "safety rules and confirmations still apply" in lines[head]
    assert lines[head + 1].startswith("- Tool keys: v or 1 select")


# ------------------------------------------------------------------ modes
FACT = "r or 2 rectangle"
PREFER_KEYS = "Prefer the tool keys"
DRAGS = "Canvas drawing needs real mouse drags"
LOOK = "Before done, look at the latest screenshot"


def test_a_run_that_acts_gets_the_facts_and_every_acting_line():
    text = "\n".join(tips_for("Excalidraw", platform="macos")[1])
    assert FACT in text and PREFER_KEYS in text and DRAGS in text and LOOK in text


def test_a_dry_run_is_never_told_to_look_for_its_drawing():
    # Its screenshot keeps showing the original screen: "look ... add what is
    # missing" would make it draw again until it runs out of turns.
    text = "\n".join(tips_for("Excalidraw", platform="macos", dry_run=True)[1])
    assert FACT in text and PREFER_KEYS in text
    assert LOOK not in text and DRAGS not in text and "if nothing appears" not in text


def test_guide_gets_only_the_apps_facts():
    # Nothing runs in Guide: no line about pressing, dragging or checking.
    _, lines = tips_for("Excalidraw", platform="macos", guide=True, dry_run=True)
    text = "\n".join(lines)
    assert FACT in text and "Mermaid to Excalidraw" in text and len(lines) == len(TIPS[0].lines)
    assert PREFER_KEYS not in text and DRAGS not in text and LOOK not in text and "Drive mode" not in text


def test_context_without_tips_has_no_tips_block():
    assert "tips for" not in context_with(None)


# ------------------------------------------------------------------ brain
def contexts(provider):
    return [c["messages"][1].content for c in provider.calls]


def test_the_model_sees_tips_when_the_task_names_the_app():
    brain, provider, _, _ = make('done "ok"\n')
    asyncio.run(brain.run("Now draw a flowchart in Excalidraw"))
    (ctx,) = contexts(provider)
    assert HEAD in ctx and "r or 2 rectangle" in ctx and "Mermaid to Excalidraw" in ctx


def test_a_dry_run_brain_gets_no_look_before_done_line():
    brain, provider, _, _ = make('done "ok"\n', dry_run=True)
    asyncio.run(brain.run("draw a flowchart in Excalidraw"))
    ctx = contexts(provider)[0]
    assert HEAD in ctx and FACT in ctx and LOOK not in ctx and "Mode: dry-run" in ctx


def test_a_guide_brain_gets_the_facts_without_acting_lines():
    brain, provider, _, _ = make('say "Press r, then drag on the canvas."\ndone "ok"\n', guide=True)
    asyncio.run(brain.run("how do I draw a box in Excalidraw?"))
    ctx = contexts(provider)[0]
    assert HEAD in ctx and FACT in ctx and "Mode: guide" in ctx
    assert PREFER_KEYS not in ctx and DRAGS not in ctx and LOOK not in ctx


def test_words_count_only_while_a_browser_or_no_app_is_in_front():
    fronts = ["Mail", "Safari"]
    brain, provider, _, _ = make(["click 5 5\n", 'done "ok"\n'])
    brain.frontmost_app = lambda: fronts.pop(0) if len(fronts) > 1 else fronts[0]
    asyncio.run(brain.run("draw a flowchart in Excalidraw"))
    first, second = contexts(provider)
    assert "tips for" not in first and HEAD in second


def test_the_model_sees_no_tips_for_other_tasks():
    brain, provider, _, _ = make('done "ok"\n')
    asyncio.run(brain.run("reply to Anna"))
    assert "tips for" not in contexts(provider)[0]


def test_tips_follow_the_app_in_front_turn_by_turn():
    fronts = ["Mail", "Excalidraw", "Notes"]
    brain, provider, _, _ = make(["click 5 5\n", "click 6 6\n", 'done "ok"\n'])
    brain.frontmost_app = lambda: fronts.pop(0) if len(fronts) > 1 else fronts[0]
    asyncio.run(brain.run("make a quick sketch"))
    first, second, third = contexts(provider)
    assert "tips for" not in first and HEAD in second and "tips for" not in third


def test_tips_use_the_brains_platform_key(monkeypatch):
    brain_host.as_brain_host(monkeypatch, "windows")
    brain, provider, _, _ = make('done "ok"\n', platform="windows")
    asyncio.run(brain.run("draw in Excalidraw"))
    ctx = contexts(provider)[0]
    assert "ctrl+right" in ctx and "cmd+right" not in ctx


def test_tips_never_write_or_change_the_users_notes(tmp_path):
    store = AppNotes.in_data_dir(tmp_path / "data")
    store.add("Excalidraw", "Use blue for boxes")
    before = store.path.read_bytes()
    brain, provider, _, _ = make('done "ok"\n')
    brain.app_notes = store
    brain.frontmost_app = lambda: "Excalidraw"
    asyncio.run(brain.run("draw a box"))
    ctx = contexts(provider)[0]
    assert "- Use blue for boxes" in ctx and HEAD in ctx
    assert store.path.read_bytes() == before  # untouched
    assert store.all() == {"Excalidraw": ["Use blue for boxes"]}  # no tip became a note
    assert json.loads(before)["apps"] == {"Excalidraw": ["Use blue for boxes"]}


def test_without_a_notes_store_tips_still_reach_the_model():
    brain, provider, _, _ = make('done "ok"\n')  # notes off: no store
    brain.frontmost_app = lambda: "Excalidraw"
    asyncio.run(brain.run("draw a box"))
    assert HEAD in contexts(provider)[0] and "notes for" not in contexts(provider)[0]
