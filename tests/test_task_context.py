"""What a new task inherits from the ones before it. No WebSocket, capture,
input or model service: a synthetic app (test_routines.App) and fake planners.

- A run_task (MCP, control channel) that names a mode lends it to that task
  only. It used to switch the session for good: the app never hears of the
  change, so every later request the user typed ran in dry-run while the app
  showed Background, and nothing happened on screen.
"""

import asyncio

import pytest

from freefall.decide.fake import FakeDecider
from freefall.providers.fake import FakeProvider
from test_routine_steps import BUTTON, FIELD, SEND
from test_routines import App, app


class Broken(FakeProvider):
    async def stream(self, *args, **kwargs):
        raise RuntimeError("model down")
        yield  # an async generator, like a real provider


def planner(monkeypatch, model):
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: model)
    return model


async def stopped_while_acting(client):
    """Stop the running task while its first command waits for the client."""
    await asyncio.wait_for(client.blocked.wait(), timeout=4)
    await client.session.call("stop")
    client.reply, client.approve = {"ok": True}, True
    client.blocked.clear()
    client.frame(FIELD, BUTTON, SEND)  # a fresh frame after Stop, as a client sends


@pytest.mark.parametrize("end", ["done", "failed", "stopped", "instant"])
def test_a_run_task_mode_is_for_that_task_only(tmp_path, monkeypatch, end):
    async def run():
        async with app(tmp_path, monkeypatch, mode="background") as client:
            s = client.session
            if end == "failed":
                planner(monkeypatch, Broken())
            else:
                planner(monkeypatch, FakeProvider(script=['press cmd+t\ndone "opened a tab"\n']))
            if end == "stopped":
                client.reply = None  # the client holds the first command until Stop
            text = "next tab" if end == "instant" else "open a tab for the docs"
            await s.call("run_task", text=text, mode="dry-run")
            assert s.mode == "dry-run"  # while it runs, the task's own mode
            if end == "stopped":
                await stopped_while_acting(client)
            else:
                await asyncio.wait_for(s.job, timeout=4)
            assert s.mode == "background"
            if end != "failed":
                assert {c["mode"] for c in client.commands} == {"dry-run"}
            # The user's next request runs in the session's (the app's) mode.
            model = planner(monkeypatch, FakeProvider(script=['press cmd+t\ndone "opened a tab"\n']))
            await client.ask("look up train times")
            assert len(model.calls) == 1 and client.commands[-1]["mode"] == "background"
            assert s.mode == "background"

    asyncio.run(run())


def test_drive_lent_to_one_task_does_not_end_the_sessions_mode_when_consent_goes(tmp_path, monkeypatch):
    """Drive consent withdrawn while a run_task borrows Drive stops that task
    and leaves the session in its own mode, not in dry-run."""
    monkeypatch.setattr("freefall.server.session.get_decider", lambda *_: FakeDecider({"step_done": 1.0}))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")  # a real planner spec: scripted ones never drive

    async def run():
        client = App(tmp_path)
        s = client.session
        try:
            await s.create(
                dict(mode="background", modes=["background", "drive"], drive_consent=True, target_app="FixtureApp")
            )
            client.frame(FIELD, BUTTON, SEND)
            s.cfg.provider = "openrouter:test/planner"
            planner(monkeypatch, FakeProvider(script=['press cmd+t\ndone "opened a tab"\n']))
            client.reply = None
            await s.call("run_task", text="open a tab for the docs", mode="drive")
            await asyncio.wait_for(client.blocked.wait(), timeout=4)
            assert s.mode == "drive"
            await client.receive("client.state", held=[], pointer={"x": 10, "y": 10}, drive_consent=False)
            assert s.job.done() and s.mode == "background"
            # Without consent, Drive is never lent again.
            with pytest.raises(ValueError, match="consent"):
                await s.call("run_task", text="open a tab for the docs", mode="drive")
            assert s.mode == "background"
        finally:
            await s.close()

    asyncio.run(run())
