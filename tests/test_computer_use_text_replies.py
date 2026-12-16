"""A Gemini computer-use model that writes its actions as text (Freefall
command lines, or "I will click ...") and calls none of its functions runs
nothing. Such a turn used to end the task as if the model had asked the user,
which the app shows as finished, and its text was spoken. Now that text is
not spoken, the model is told to act through its functions, and a second
such reply before it acts ends the task with an error. A real question, a
handover to the user or a final answer in text (also one that reads out
someone else's message) ends the run as before. A planner request also tells
the model to act only through its functions; Guide and the Live grounder do
not get that note.

Offline: every model reply comes from an httpx MockTransport.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from unittest.mock import patch

import httpx
import pytest

from freefall.act.executor import Executor
from freefall.act.quartz import DryRunBackend
from freefall.brain import Brain, BrainConfig
from freefall.capture.ring import FrameRing
from freefall.clock import SessionClock
from freefall.decide.fake import FakeDecider
from freefall.providers import _http
from freefall.providers import gemini_computer_use as cu
from freefall.providers.base import Delta, Message, ReplyCutOff
from freefall.providers.fake import FakeProvider
from freefall.safety.gate import SafetyGate
from freefall.safety.killswitch import KillSwitch
from freefall.server.session import failure_message
from freefall.types import DisplayGeometry, Frame

DISPLAY = DisplayGeometry(1, 0, 0, 1280, 800, 1.0)
FAILED = "the model replied in text instead of acting"
# What gemini-4-neon wrote instead of calling its functions.
IMITATION = 'press cmd+t\ntype "web.whatsapp.com"\npress return\n'


def sse(*parts: dict) -> bytes:
    return f"data: {json.dumps({'candidates': [{'content': {'parts': list(parts)}}]})}\n\n".encode()


def text(s: str) -> bytes:
    return sse({"text": s})


def call(name: str, **args) -> bytes:
    return sse({"functionCall": {"name": name, "args": args}})


@contextmanager
def replies(*bodies: bytes):
    """Answer each request with the next SSE body (the last one repeats).
    Yields the JSON payloads the provider sent."""
    sent: list[dict] = []

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, content=bodies[min(len(sent), len(bodies)) - 1])

    orig = dict(_http._clients)
    _http._clients.clear()
    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    with patch.object(_http, "client", return_value=client):
        try:
            yield sent
        finally:
            asyncio.run(client.aclose())
            _http._clients.clear()
            _http._clients.update(orig)


def request_text(payload: dict) -> str:
    return "\n".join(p.get("text", "") for c in payload["contents"] for p in c["parts"])


def make(max_turns: int = 4, guide: bool = False):
    clock = SessionClock()
    ring = FrameRing()
    ring.push(Frame(b"\xff\xd8jpeg", 1280, 800, clock.now(), display=DISPLAY))
    backend = DryRunBackend()
    ks = KillSwitch()
    decider = FakeDecider({"risk": 0, "step_done": 0.9})
    brain = Brain(
        provider=cu.GeminiComputerUseProvider(api_key="fixture"),
        decider=decider,
        ring=ring,
        executor=Executor(backend, clock, ks),
        gate=SafetyGate(decider),
        clock=clock,
        killswitch=ks,
        config=BrainConfig(max_turns=max_turns, app_response_timeout_s=0.01, guide=guide),
        printer=lambda msg: None,
    )
    return brain, backend


# ------------------------------------------------------------------ the loop


def test_actions_written_as_text_get_one_nudge_then_the_task_fails():
    brain, backend = make()
    with replies(text(IMITATION)) as sent:
        result = asyncio.run(brain.run("open WhatsApp Web"))
    # Not "asked" (shown as finished) and not "done": nothing ran.
    assert result.status == "error" and result.error == FAILED
    assert result.turns == 2 and len(sent) == 2
    assert backend.posted == []
    # The second request told the model to act through its functions, and
    # not to "reply with commands only", which is what it imitated.
    assert "calling your computer-use functions" not in request_text(sent[0])
    assert "calling your computer-use functions" in request_text(sent[1])
    assert "no valid command lines" not in request_text(sent[1])
    # It says the reply called no function, never that nothing happened on
    # screen: an earlier turn may have sent something, which must not be
    # sent again.
    assert "called none of your functions" in request_text(sent[1])
    assert "nothing happened" not in request_text(sent[1])
    # The text it wrote was never spoken, and the typed text it wrote out
    # never becomes the task's summary.
    assert brain.said == [] and [t.command for t in brain.timings] == []
    assert "whatsapp" not in result.summary.lower()
    assert failure_message(result) == f"Task failed: {FAILED}"


def test_after_the_nudge_the_model_acts_and_the_run_goes_on():
    brain, backend = make()
    with replies(text(IMITATION), call("click_at", x=500, y=500), text("Opened WhatsApp Web.")) as sent:
        result = asyncio.run(brain.run("open WhatsApp Web"))
    assert len(sent) == 3
    assert [e.kind for e in backend.posted][:3] == ["mouse_move", "mouse_down", "mouse_up"]
    # The final answer in text ends the run as before, and is spoken.
    assert result.status == "asked" and result.summary == "Opened WhatsApp Web."
    assert brain.said == ["Opened WhatsApp Web."]


def test_a_turn_that_acts_resets_the_nudge():
    brain, backend = make(max_turns=6)
    with replies(
        text("I will click the search box."),
        call("click_at", x=500, y=500),
        text("Now I'll type the address."),
        call("type_text_at", x=500, y=100, text="web.whatsapp.com", press_enter=True),
        text("Opened WhatsApp Web."),
    ) as sent:
        result = asyncio.run(brain.run("open WhatsApp Web"))
    # Each text reply came after a turn that acted, so each got its own
    # nudge instead of failing the task.
    assert len(sent) == 5
    assert ["calling your computer-use functions" in request_text(p) for p in sent] == [
        False,
        True,
        False,
        True,
        False,
    ]
    assert result.status == "asked" and result.summary == "Opened WhatsApp Web."
    assert brain.said == ["Opened WhatsApp Web."]


def test_two_text_replies_in_a_row_fail_even_after_an_earlier_action():
    brain, _ = make(max_turns=6)
    with replies(
        call("click_at", x=500, y=500), text("I will type the address."), text("Let me type the address.")
    ) as sent:
        result = asyncio.run(brain.run("open WhatsApp Web"))
    assert result.status == "error" and result.error == FAILED
    assert len(sent) == 3


def test_with_no_turn_left_for_the_nudge_the_task_fails_at_once():
    brain, _ = make(max_turns=1)
    with replies(text("I will click the search box and type the address.")) as sent:
        result = asyncio.run(brain.run("open WhatsApp Web"))
    assert result.status == "error" and result.error == FAILED
    assert result.turns == 1 and len(sent) == 1


def test_a_question_in_text_still_hands_over_to_the_user():
    brain, _ = make()
    with replies(text("Which contact should I message, Ana or Bruno?")) as sent:
        result = asyncio.run(brain.run("message my friend"))
    assert result.status == "asked" and result.turns == 1 and len(sent) == 1
    assert result.summary == "Which contact should I message, Ana or Bruno?"
    assert brain.said == ["Which contact should I message, Ana or Bruno?"]


@pytest.mark.parametrize(
    "reply",
    [
        "I am waiting for you to scan the QR code.",
        "Estou esperando você escanear o QR code.",
        "Vou esperar você fazer login.",
        "I will send the message once you confirm.",
        "Vou enviar a mensagem quando você confirmar.",
        "Waiting on you: please log in",
        "Key points: the meeting is at 3pm",
        "Sending failed: no internet connection",
    ],
)
def test_a_handover_or_final_answer_in_text_ends_the_run_as_asked(reply):
    brain, _ = make()
    with replies(text(reply)) as sent:
        result = asyncio.run(brain.run("open WhatsApp Web and send Ana the message"))
    # The model holds back for the user, or has finished: never nudged to act.
    assert result.status == "asked" and result.turns == 1 and len(sent) == 1
    assert result.summary == reply and brain.said == [reply]


@pytest.mark.parametrize(
    "answer",
    [
        'A última mensagem da Ana diz: "Vou buscar as crianças às 5".',
        "A Ana escreveu: Vou mandar o documento amanhã.",
        'Ana wrote: "I\'ll send the report tomorrow."',
        "Vamos acessar o site amanhã, disse o Carlos.",
    ],
)
def test_reading_out_a_message_is_an_answer(answer):
    brain, _ = make()
    with replies(text(answer)) as sent:
        result = asyncio.run(brain.run("lê a última mensagem da Ana no WhatsApp"))
    assert result.status == "asked" and len(sent) == 1
    assert result.summary == answer and brain.said == [answer]


def test_a_reply_read_out_after_sending_is_an_answer():
    brain, backend = make()
    reply = 'Mensagem enviada. A Ana respondeu: "vou mandar o documento amanhã"'
    with replies(call("click_at", x=500, y=500), text(reply)) as sent:
        result = asyncio.run(brain.run("manda oi pra Ana e me diz o que ela responder"))
    assert len(sent) == 2 and [e.kind for e in backend.posted][:3] == ["mouse_move", "mouse_down", "mouse_up"]
    assert result.status == "asked" and result.summary == reply and brain.said == [reply]


def test_held_narration_is_spoken_when_the_reply_breaks_off():
    class Restarting(FakeProvider):
        actions_as_text = False  # holds its say lines like the computer-use provider

        async def stream(self, messages, **kw):
            self.calls.append({"messages": messages})
            if len(self.calls) == 1:
                yield Delta('say "Opening a new tab"\n', 0)
                yield Delta("click 999 999\n", 0, attempt=1)  # a retry that chose another plan
            else:
                yield 'done "ok"\n'

    brain, backend = make(max_turns=2)
    brain.provider = Restarting()
    asyncio.run(brain.run("open a new tab"))
    # The turn stopped at the divergence, but what the model said before it
    # was still said, as it would have been without the hold.
    assert brain.said[0] == "Opening a new tab"
    assert backend.posted == []


def test_a_cut_off_reply_is_neither_nudged_nor_silenced():
    class CutOff(FakeProvider):
        actions_as_text = False

        async def stream(self, messages, **kw):
            self.calls.append({"messages": messages})
            if len(self.calls) == 1:
                yield 'say "I will open a new tab"\n'
                yield "press cm"  # the unfinished last line
                # Even a flag left set must not count: the reply never ended.
                self.actions_as_text = True
                raise ReplyCutOff("response cut off", reason="max_tokens")
            self.actions_as_text = False
            yield 'say "Opened a new tab."\n'

    brain, backend = make(max_turns=3)
    brain.provider = CutOff()
    result = asyncio.run(brain.run("open a new tab"))
    second = brain.provider.calls[1]["messages"][1].content
    # The cut-off reply's narration was said, the model was told it was cut
    # off and was not told it wrote its actions as text.
    assert brain.said[0] == "I will open a new tab"
    assert "cut off at the output token limit" in second
    assert "calling your computer-use functions" not in second
    assert result.status == "asked" and result.summary == "Opened a new tab."
    assert backend.posted == []


def test_narration_with_a_function_call_is_spoken_before_the_action():
    brain, backend = make()
    with replies(text("I will click the search box.") + call("click_at", x=500, y=500), text("Done.")):
        result = asyncio.run(brain.run("open WhatsApp Web"))
    assert result.status == "asked"
    assert [t.command for t in brain.timings][:2] == ['say "I will click the search box."', "click 640 400"]
    assert brain.said[0] == "I will click the search box."


def test_guide_answers_in_text_even_when_it_reads_like_commands():
    # Guide never acts: text is how it answers, so nothing is held or nudged.
    brain, backend = make(guide=True)
    steps = '1. press cmd+space\n2. type "Terminal"\n3. press return'
    with replies(text(steps)) as sent:
        result = asyncio.run(brain.run("how do I open Terminal?"))
    assert result.status == "done" and len(sent) == 1
    assert brain.said == ["1. press cmd+space", '2. type "Terminal"', "3. press return"]
    assert backend.posted == []


# -------------------------------------------------------------- the provider


def test_provider_flags_only_a_reply_that_writes_actions_and_calls_nothing():
    provider = cu.GeminiComputerUseProvider(api_key="fixture")

    async def read():
        return [c async for c in provider.stream([Message("user", "open WhatsApp Web")])]

    with replies(
        text(IMITATION),
        text("I will click the search box.") + call("click_at", x=500, y=500),
        text("Which chat should I open?"),
    ):
        # Still shown as say lines; nothing in the text runs.
        assert asyncio.run(read()) == [
            'say "press cmd+t"\n',
            'say "type \\"web.whatsapp.com\\""\n',
            'say "press return"\n',
        ]
        assert provider.actions_as_text is True
        # Narration that comes with a function call is fine.
        assert asyncio.run(read()) == ['say "I will click the search box."\n', "click 640 400\n"]
        assert provider.actions_as_text is False
        asyncio.run(read())
        assert provider.actions_as_text is False


def test_the_request_tells_the_model_to_act_only_through_its_functions():
    brain, _ = make()
    with replies(text("Opened WhatsApp Web.")) as sent:
        asyncio.run(brain.run("open WhatsApp Web"))
    system = sent[0]["systemInstruction"]["parts"][0]["text"]
    # After Freefall's prompt, which asks text models for command lines.
    assert system.endswith(cu.FUNCTIONS_ONLY_NOTE)
    assert system.index("Reply with command lines ONLY") < system.index(cu.FUNCTIONS_ONLY_NOTE)


def test_guide_requests_do_not_tell_the_model_to_act():
    brain, _ = make(guide=True)
    with replies(text("Click the green Send button at the bottom right.")) as sent:
        asyncio.run(brain.run("how do I send this?"))
    assert cu.FUNCTIONS_ONLY_NOTE not in sent[0]["systemInstruction"]["parts"][0]["text"]


def test_the_live_grounder_request_has_no_planner_note():
    from freefall.live.resolve import ProviderGrounder

    grounder = ProviderGrounder.__new__(ProviderGrounder)
    grounder.provider = cu.GeminiComputerUseProvider(api_key="fixture")
    grounder.calls = grounder.input_tokens = grounder.output_tokens = 0
    frame = Frame(b"\xff\xd8jpeg", 1280, 800, 0.0, display=DISPLAY)
    with replies(call("click_at", x=500, y=500)) as sent:
        assert asyncio.run(grounder.locate("Send", frame)) == (640, 400)
    assert sent[0]["systemInstruction"]["parts"][0]["text"] == (
        "You are a GUI grounding model. Output one command line only."
    )


@pytest.mark.parametrize(
    "reply",
    [
        IMITATION,
        "click 500 300",
        "1. click 500 300\n2. press return",
        "`press return`",
        "click 500",  # a command line with a slip in it
        "```\npress cmd+t\npress return\n```",
        'press return\ndone "Opened the page"',
        "I will click the search box.",
        "Let me type the address in the search bar.",
        "Now I'll press Enter to load the page.",
        "I\u2019m typing the message now.",
        "Vou clicar no contato da Ana.",
        "Agora vou digitar a mensagem.",
        "Estou digitando a mensagem.",
        # What a type line would type is not read as talk to the user.
        'type "are you there?"\npress return',
        "type \u201cOi, tudo bem com você?\u201d\npress return",
        # A question inside quotes asks the user nothing.
        'Vou abrir o artigo "Como funciona?"',
        'I will open the article "How does it work?"',
        # An interjection first: the next sentence is the one that counts.
        "Ok. Vou clicar no botão Enviar.",
        "Certo! Vou abrir o WhatsApp Web.",
        "Okay. I will click the search box.",
        "Sure. Let me type the address.",
        # A colon after an announced action does not make it someone's words.
        "Vou digitar: oi Ana",
        "I will type: hello Ana",
        "Vou abrir o WhatsApp — e depois a conversa da Ana.",
        "I will open WhatsApp — then the chat with Ana.",
        # One opening line before lines that all parse as commands.
        'Ok, vou fazer assim:\npress cmd+t\ntype "web.whatsapp.com"\npress return',
        'Here is what I will do:\npress cmd+t\ntype "web.whatsapp.com"\npress return',
    ],
)
def test_text_that_writes_actions_is_recognised(reply):
    assert cu.imitates_actions(reply)


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "Which contact should I message, Ana or Bruno?",
        "Should I click Send?",
        "I will send it once you confirm. Is that OK?",
        "Qual contato devo abrir?",
        "The message was sent to Ana.",
        "I opened WhatsApp Web and sent the message.",
        "I can't find a chat named Ana on the screen.",
        'done "Opened WhatsApp Web"',
        'say "Which contact?"',
        'note "Ana has two chats"',
        "Press Enter to send the message.",
        "Press Enter to send",
        # Handovers and requests for confirmation, addressed to the user.
        "I am waiting for you to scan the QR code.",
        "Estou esperando você escanear o QR code.",
        "I'll wait for you to log in.",
        "Vou esperar você fazer login.",
        "I will send the message once you confirm.",
        "Vou enviar a mensagem quando você confirmar.",
        "Waiting on you: please log in",
        "wait for you to log in",
        "Estou aguardando o login.",
        "Aguardando sua confirmação.",
        'type "Oi Ana"\npress return\nPlease confirm before I send it.',
        # Final answers and explanations that start with a command word.
        "Key points: the meeting is at 3pm",
        "Scroll down to see more results",
        "Sending failed: no internet connection",
        "Hold on, the page is still loading",
        "Copy the code and paste it here",
        "press release: Apple announced new Macs",
        "1. Press Command + Space\n2. Type Terminal\n3. Press Return",
        # Waiting is not announced as an action.
        "I'll wait for the page to load.",
        "Vou aguardar a página carregar.",
        # A question beside a command line: the user is asked.
        "Which contact?\nclick 300 400",
        # How-to steps or a list under a heading: an answer for the user.
        "Here is the summary:\n- scroll down for more\n- click the link to open",
        "Steps:\n1. Press Command + Space\n2. type Safari",
        # Someone else's words, quoted or reported.
        'A última mensagem da Ana diz: "Vou buscar as crianças às 5".',
        "A Ana escreveu: Vou mandar o documento amanhã.",
        'Ana wrote: "I\'ll send the report tomorrow."',
        "Ana wrote: 'I'll send the report tomorrow.'",
        "Ana said \u2018I\u2019ll send it tomorrow\u2019.",
        "O Carlos disse \u00abvou abrir a loja às 9\u00bb.",
        "Vamos acessar o site amanhã, disse o Carlos.",
        'Mensagem enviada. A Ana respondeu: "vou mandar o documento amanhã"',
        # Only a reply that starts by announcing an action counts.
        "I opened the chat. Now I will close the dialog.",
        "Ok. A mensagem foi enviada.",
        "Okay. The message was sent.",
        # A colon or a spaced dash after a name: someone's words.
        "Ana wrote: I'll send it tomorrow.",
        "Ana — vou mandar o documento amanhã.",
        "Carlos — I'll open the store at 9.",
        "Vou buscar as crianças às 5 — disse a Ana.",
        "I'll pick up the kids at 5 — Ana said.",
        'Ana perguntou: "Você vem amanhã?"',
        'Ana asked: "Are you coming tomorrow?"',
        # An opening line counts only before lines that all parse as commands.
        "Qual contato?\nclick 300 400",
        "Resumo:\n- scroll down para ver mais\n- click no link",
        "Resumo da conversa:\nA Ana disse que vem.\nclick 300 400",
    ],
)
def test_questions_and_final_answers_are_not_actions(reply):
    assert not cu.imitates_actions(reply)
