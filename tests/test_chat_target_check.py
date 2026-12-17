"""Typing and sending in a chat wait for a look at the chat (fork problem 4).

Seen live in Background mode with the Gemini planner: asked to message
"Lucas Vieira" on WhatsApp, the planner clicked another chat in the list by
its pixel position (whole-screen capture sends no element table), then typed
the message and pressed Return in the same turn. Both lines were planned on
the screenshot from before the click, so nothing checked which chat they
would land in.

Now, in a message task, a line that types, pastes or presses Return does not
run after a line of the same turn that may have opened another chat (a click
or press on anything, an `open`, a key or shortcut that moves through a list
or between chats, a typed line break). It and the rest of the turn are held;
the next turn's screenshot shows which chat is open, and the planner is told
to read its header and name it before typing. A click that only focused a
text field (the element table, or the client's result, says so) does not
count; a click on a spot clicked before always does. Typing a name without a
line break into a known search field still runs.

No model or OS input: the fake planner and the dry-run backend, as in
test_brain; the last test runs a session over a local test socket.
"""

import asyncio
import json
import time

import pytest

from freefall.act.executor import ExecResult
from freefall.brain.loop import (
    MESSAGE_WORDS,
    field_kind,
    is_messaging,
    is_search_field,
    may_switch_chat,
    types_or_sends,
)
from freefall.brain.prompt import MESSAGING_HINT
from freefall.commands import parse_line
from freefall.decide.fake import FakeDecider
from freefall.elements import ElementStore, parse_table
from test_brain import _live, _screen_moves_after_each_action, make


@pytest.fixture(autouse=True)
def no_look_before_done(monkeypatch):
    """A reply that types and sends with done now gets a look first
    (brain/loop.py `_check_before_done`), and the fake planner would answer
    it by repeating its last reply, which a planner that looks does not do.
    These tests are about which lines run, so they start without it; the
    look in a message task is tested in test_verify_before_done.py."""
    monkeypatch.setattr("freefall.brain.loop.DONE_CHECKS", 0)


TASK = "manda uma mensagem pro Lucas Vieira no WhatsApp dizendo que chego às 10"
SENT = "chego às 10"
# The chat row the planner clicked, then the message and Return in the same turn.
CLICK_AND_SEND = f'click 200 300\ntype "{SENT}"\npress return\n'
# What it writes once it has seen the chat: the name in the header, then the message.
SEND = f'note "chat: Lucas Vieira"\ntype "{SENT}"\npress return\ndone "sent"\n'
# A request with no message word and no app: only the app makes it a message.
PLAIN = "Lucas Vieira: chego às 10"


def run(scripts, task=TASK, **cfg):
    brain, provider, backend, _ = _live(
        scripts,
        decider=FakeDecider({"risk": 0, "step_done": 0.9}),
        early_done_threshold=None,
        **{"background": True, "app_client": True, **cfg},
    )
    _screen_moves_after_each_action(brain)
    return brain, provider, backend


def typed(backend):
    return [e.text for e in backend.posted if e.kind == "unicode"]


def returns(backend):
    return sum(e.kind == "key_down" and e.key == "return" for e in backend.posted)


def clicks(backend):
    return sum(e.kind == "mouse_down" for e in backend.posted)


def contexts(provider):
    return [c["messages"][1].content for c in provider.calls]


def as_client(brain, click=None):
    """Make the executor act like the app client: it runs `press #N` and
    `type #N` (the local executor cannot), and a click's result carries the
    `observed` that `click(cmd)` returns. Returns the lines that ran."""
    ran = []
    execute = brain.executor.execute

    async def client(cmd, frame):
        res = ExecResult(cmd, posted_t=brain.clock.now()) if cmd.verb.startswith("el_") else await execute(cmd, frame)
        if click is not None and cmd.verb == "click":
            res.observed = click(cmd)
        ran.append(cmd.raw)
        return res

    brain.executor.execute = client
    return ran


def test_a_message_typed_right_after_clicking_a_chat_waits_for_a_look_at_that_chat():
    brain, provider, backend = run([CLICK_AND_SEND, SEND])
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 2
    # Typed and sent once, in the turn that saw the chat; never in the click's turn.
    assert typed(backend) == [SENT] and returns(backend) == 1 and clicks(backend) == 1
    second = contexts(provider)[1]
    assert f'type "{SENT}" (held: click 200 300 ran first in this turn; its chat was not checked)' in second
    assert "press return (skipped: an earlier line was held)" in second
    assert "click 200 300 (ok)" in second
    assert "Read the name in the header of the chat open in this screenshot" in second
    assert 'write note "chat: <that name>"' in second
    # The planner is told on every turn of a message task, before it clicks.
    assert all(MESSAGING_HINT in c for c in contexts(provider))


def test_a_planner_that_clicks_the_chat_before_every_message_never_types_it():
    # It never follows the advice to type without clicking first: nothing is
    # typed or sent, in Drive mode too, until the turns run out.
    brain, provider, backend, _ = _live(f'click 200 300\ntype "{SENT}"\npress return\n')
    _screen_moves_after_each_action(brain)
    result = asyncio.run(brain.run("tell Ana I will be there at 8"))
    assert result.status == "max_turns" and typed(backend) == [] and returns(backend) == 0


def test_the_turn_after_a_wrong_chat_can_open_the_right_one_and_is_held_again():
    other_row = f'click 200 380\ntype "{SENT}"\npress return\n'
    brain, provider, backend = run([CLICK_AND_SEND, other_row, SEND])
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 3
    assert typed(backend) == [SENT] and returns(backend) == 1 and clicks(backend) == 2
    assert "(held: click 200 380 ran first" in contexts(provider)[2]


def test_lines_after_the_held_one_never_run_except_a_release():
    script = f'hold shift\nclick 200 300\ntype "{SENT}"\nsay "sent"\nrelease shift\ndone "sent"\n'
    brain, provider, backend = run([script, 'done "sent"\n'])
    result = asyncio.run(brain.run(TASK))
    assert typed(backend) == [] and brain.said == []  # no "sent" for a message that never went
    assert any(e.kind == "key_up" and e.key == "shift" for e in backend.posted)  # let go all the same
    # The held turn's done does not count: the run went on to another turn.
    assert result.status == "done" and result.turns == 2
    assert 'done "sent" (skipped: an earlier line was held)' in contexts(provider)[1]


@pytest.mark.parametrize("again", ["click 205 312", "click 200 300"])
def test_clicking_near_or_on_the_same_spot_again_is_held_again(again):
    # The first click may be the one that opened the wrong chat, and rows move
    # between turns: a spot clicked before proves nothing.
    brain, provider, backend = run([CLICK_AND_SEND, f'{again}\ntype "{SENT}"\npress return\ndone "sent"\n', SEND])
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 3
    assert typed(backend) == [SENT] and returns(backend) == 1 and clicks(backend) == 2
    assert f"(held: {again} ran first" in contexts(provider)[2]


def test_a_click_the_client_says_focused_a_text_field_does_not_hold_typing():
    brain, provider, backend = run([f'click 640 760\ntype "{SENT}"\npress return\ndone "sent"\n'])
    execute = brain.executor.execute

    async def focusing(cmd, frame):
        res = await execute(cmd, frame)
        if cmd.verb == "click":
            res.observed = {"via": "ax-focus", "role": "AXTextArea"}  # the message box took focus
        return res

    brain.executor.execute = focusing
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 1
    assert typed(backend) == [SENT] and returns(backend) == 1


def test_a_click_the_client_says_pressed_something_holds_typing():
    brain, provider, backend = run([CLICK_AND_SEND, SEND])
    execute = brain.executor.execute

    async def pressing(cmd, frame):
        res = await execute(cmd, frame)
        res.observed = {"via": "ax-press", "role": "AXButton"}
        return res

    brain.executor.execute = pressing
    asyncio.run(brain.run(TASK))
    assert typed(backend) == [SENT] and "(held: click 200 300" in contexts(provider)[1]


W, H = 1280, 831  # test_brain's frame
ROW = dict(n=1, role="AXRow", title="Lucas Silva", x=0, y=270, w=420, h=60)
BOX = dict(n=2, role="AXTextArea", placeholder="Type a message", x=440, y=740, w=800, h=40)
SEARCH = dict(n=3, role="AXTextField", title="Search or start a new chat", x=0, y=80, w=420, h=40)


def with_table(brain):
    store = ElementStore()
    # A read newer than any frame of the test, so every turn lists it.
    store.put(parse_table(dict(table="t1", frame_seq=1 << 20, frame=[W, H], elements=[ROW, BOX, SEARCH])))
    brain.elements = store


def test_with_an_element_table_the_held_line_names_what_the_click_hit():
    brain, provider, backend = run([CLICK_AND_SEND, SEND])
    with_table(brain)
    asyncio.run(brain.run(TASK))
    assert typed(backend) == [SENT]
    assert 'click 200 300 (on row "Lucas Silva") ran first in the same turn' in contexts(provider)[1]


@pytest.mark.parametrize(
    "first, held",
    [
        (f'press #1\ntype #2 "{SENT}"\npress return\ndone "sent"\n', True),  # pressed the chat row
        (f'click 840 760\ntype "{SENT}"\npress return\ndone "sent"\n', False),  # clicked into the message box
        (f'press #2\ntype "{SENT}"\npress return\ndone "sent"\n', False),  # pressed the message box
        (f'type #2 "{SENT}"\npress return\ndone "sent"\n', False),  # typed straight into it
    ],
)
def test_with_an_element_table_only_lines_that_may_open_a_chat_hold_typing(first, held):
    brain, provider, backend = run([first, SEND])
    with_table(brain)
    ran = as_client(brain)
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == (2 if held else 1)
    assert sum(SENT in line for line in ran) == 1 and ran.count("press return") == 1


def test_return_that_opens_a_search_result_holds_the_message_after_it():
    script = f'type "Lucas Vieira"\npress return\ntype "{SENT}"\npress return\n'
    brain, provider, backend = run([script, SEND])
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 2
    assert typed(backend) == ["Lucas Vieira", SENT] and returns(backend) == 2
    assert f'type "{SENT}" (held: press return ran first' in contexts(provider)[1]


def test_opening_a_chat_app_makes_any_task_a_message_task():
    # The request names no app and no message word; the planner opened WhatsApp.
    script = f'open "WhatsApp"\nclick 200 300\ntype "{SENT}"\npress return\n'
    brain, provider, backend = run([script, SEND], task=PLAIN)
    result = asyncio.run(brain.run(PLAIN))
    assert result.status == "done" and typed(backend) == [SENT] and returns(backend) == 1
    assert MESSAGING_HINT not in contexts(provider)[0] and MESSAGING_HINT in contexts(provider)[1]


def test_the_app_the_client_works_in_makes_a_message_task():
    brain, provider, backend = run([CLICK_AND_SEND, SEND])
    brain.notes_app = lambda: "WhatsApp"
    asyncio.run(brain.run(PLAIN))
    assert typed(backend) == [SENT] and returns(backend) == 1


def test_other_tasks_still_click_type_and_press_return_in_one_turn():
    script = 'click 640 120\ntype "cats"\npress return\ndone "searched"\n'
    brain, provider, backend = run([script])
    result = asyncio.run(brain.run("search for cats in Brave"))
    assert result.status == "done" and result.turns == 1 and typed(backend) == ["cats"]
    assert MESSAGING_HINT not in contexts(provider)[0]


def test_dry_run_has_nothing_to_check():
    brain, provider, backend, _ = make(
        [CLICK_AND_SEND + 'done "sent"\n'], decider=FakeDecider({"risk": 0, "step_done": 0.9})
    )
    result = asyncio.run(brain.run(TASK))
    assert result.turns == 1 and "held" not in " ".join(brain.confirmed)
    assert MESSAGING_HINT not in contexts(provider)[0]


@pytest.mark.parametrize(
    "task, apps, expected",
    [
        (TASK, (), True),
        ("send Ana the report on Slack", (), True),
        ("reply to Bob", (), True),
        ("responde o Lucas", (), True),
        ("manda pro Lucas que chego às 10", (), True),
        ("escreve para a Ana", (), True),
        ("manda um zap pra Ana", (), True),
        (PLAIN, ("https://web.whatsapp.com",), True),
        (PLAIN, ("Messages",), True),
        (PLAIN, ("Signal",), True),
        (PLAIN, ("Microsoft Teams",), True),
        # Said the way people say it (the reviewer's misses).
        ("avisa o Lucas Vieira que chego às 10", (), True),
        ("avise a Ana que atrasei", (), True),
        ("fala pro Lucas Vieira no whats que chego às 10", (), True),
        ("fala com o Lucas", (), True),
        ("diz pro Lucas Vieira que chego às 10", (), True),
        ("pergunta pro Lucas se ele vem", (), True),
        ("conta pra Ana que passei", (), True),
        ("conte para o Lucas que passei", (), True),
        ("manda o link do vídeo pro grupo da família", (), True),
        ("envia aos clientes o aviso", (), True),
        ("manda no wpp pro Lucas", (), True),
        ("abre o zapzap", (), True),
        ("manda no zap", (), True),
        ("no Teams, avisa o time", (), True),
        ("open Messages and tell mom I'm coming", (), True),
        ("text Lucas Vieira that I'm late", (), True),
        ("please text mom that I'm late", (), True),
        ("tell Lucas I'm late", (), True),
        ("ping the team about the deploy", (), True),
        ("send Lucas the link", (), True),
        ("send it to Lucas on Signal", (), True),
        ("dm Lucas", (), True),
        ("pede pro Lucas trazer o carregador", (), True),
        ("chama o Lucas pra jantar", (), True),
        ("convida a Ana pra festa", (), True),
        ("deseja feliz aniversário pra Ana", (), True),
        ("lembra o Lucas de trazer o carregador", (), True),
        ("manda um whats pro Lucas", (), True),
        ("can you text Lucas that I'm late", (), True),
        ("could you tell Lucas I'm late", (), True),
        ("can you please let Lucas Vieira know I'm late", (), True),
        ("let Lucas know I'm late", (), True),
        ("ask Lucas if he is coming", (), True),
        ("would you ask Ana whether she is free", (), True),
        ("remind Lucas to bring the charger", (), True),
        ("write to Lucas that I'm late", (), True),
        ("notify Lucas I'm late", (), True),
        ("texta o Lucas", (), True),
        ("agradece a Ana", (), True),
        ("drop Ana a line", (), True),
        ("tell the team that the build is done", (), True),
        ("pede pro Edgar trazer o bolo", (), True),  # a name that ends like an infinitive
        ("chama o Oscar pra jantar", (), True),
        # Lowercase names that end like an infinitive; groups and roles; Claude and Alexa as people.
        ("pede pro edgar trazer o carregador", (), True),
        ("pede pro walter ligar", (), True),
        ("pede pra ester comprar pão", (), True),
        ("pede pra jennifer mandar o arquivo", (), True),
        ("deseja parabéns pro edgar", (), True),
        ("chama o edgar pra jantar", (), True),
        ("chama a galera pra jogar", (), True),
        ("lembra a Ana da reunião", (), True),
        ("lembra o Lucas do dentista", (), True),
        ("lembra a Ana sobre a reunião", (), True),
        ("lembra o pessoal da reunião", (), True),
        ("Lucas, avisa ele que eu atraso", (), True),
        ("tell the boss I'm late", (), True),
        ("let the team know I'm late", (), True),
        ("let the boss know", (), True),
        ("remind the team to submit the report", (), True),
        ("ask the team if they are free", (), True),
        ("ask Ana what time she arrives", (), True),
        ("text the plumber I'm late", (), True),
        ("text the landlord that rent is paid", (), True),
        ("write to the team about the delay", (), True),
        ("drop the team a line", (), True),
        ("send the team the link", (), True),
        ("tell Claude I'm running late", (), True),
        ("let Claude know I'm late", (), True),
        ("ask Claude if he can come", (), True),
        ("manda pro Claude que eu atraso", (), True),
        ("tell Alexa I'm late", (), True),
        # Not messages, though some words could name a chat app.
        ("open YouTube in Brave", (), False),
        ("abre o YouTube no Brave", ("Brave Browser",), False),
        ("ask chat.openai.com for a recipe", (), False),
        ("tell me the weather", (), False),
        ("search for the best football teams in Brave", (), False),
        ("search for teams", (), False),
        ("check the wifi signal", (), False),
        ("fix the error messages in the console", (), False),
        ("open the commit messages", (), False),
        ("mostra as mensagens de erro", (), False),
        ("abre o vídeo do Zap", (), False),
        ("manda o PDF para impressão", (), False),
        ("envia o formulário para o servidor", (), False),
        ("me avisa quando terminar", (), False),
        ("diz para mim a previsão do tempo", (), False),
        ("paga a conta para mim", (), False),
        ("send the file to the printer", (), False),
        ("send this to the trash", (), False),
        ("copy the text to the clipboard", (), False),
        ("type the text in the box", (), False),
        ("ping google.com in the terminal", (), False),
        ("ping 8.8.8.8", (), False),
        ("ping localhost", (), False),
        ("whats the weather in Tokyo", (), False),
        ("conta pra mim quantas abas estão abertas", (), False),
        ("manda o relatório pro e-mail", (), False),
        ("envia o código pro GitHub", (), False),
        ("show me the messages in the server logs", (), False),
        ("let me know when it finishes", (), False),
        ("can you tell me the time", (), False),
        ("remind me to drink water", (), False),
        ("write to the file", (), False),
        ("ask ChatGPT to summarize this page", (), False),
        ("ask Siri to set a timer", (), False),
        ("write to stdout", (), False),
        ("let Docker know", (), False),
        ("remind Chrome to update", (), False),
        ("pede um Uber pra casa", (), False),
        ("chama o Uber pra casa", (), False),
        ("pede o almoço pra casa", (), False),
        ("pede pra abrir o Chrome", (), False),
        ("lembra de comprar pão", (), False),
        ("lembra a senha do wifi", (), False),
        ("deseja aplicar as mudanças para todos", (), False),
        ("can you tell the time in Tokyo", (), False),
        ("tell the difference between a and b", (), False),
        ("ask Claude to summarize this page", (), False),
        ("remind Alexa to turn off the lights", (), False),
        ("lembra de comprar pão pra amanhã", (), False),
        ("chama a função para validar o form", (), False),
        ("manda pro Spotify essa música", (), False),
        ("pede uma pizza pro almoço", (), False),
        ("let the page load and know", (), False),
        ("ping the server", (), False),
        ("text the document to speech", (), False),
        ("ask the question about pricing on the site", (), False),
        ("avisa a impressora", (), False),
    ],
)
def test_message_tasks(task, apps, expected):
    assert is_messaging(task, apps) is expected


# A review's 92 ways to ask for a message (Portuguese and English). Each is
# a message task but "chama o Lucas" (it may be a phone call). Guards against
# a fix for a false positive that drops a real message.
MESSAGE_TASKS = """
pede pro edgar trazer o carregador
pede pro Edgar trazer o carregador
pede pro oscar trazer o bolo
pede pra ester comprar pão
pede pro valdir passar aqui
pede pro walter ligar
pede pra jennifer mandar o arquivo
pede pro roger confirmar
pede pra Ana trazer o carregador
pede pra mãe comprar pão
pede pro meu irmão trazer o carregador
pede pro pessoal trazer bebida
pede pros meninos chegarem cedo
pede pra galera confirmar presença
chama o Lucas pra jantar
chama a Ana pro cinema
chama o pessoal pro churrasco
chama a galera pra jogar
chama o edgar pra jantar
chama o Lucas
chama a Ana no zap
convida a Ana pra festa
convida o Lucas para o aniversário
convida o pessoal pra festa de sábado
convida a turma pro churrasco
deseja feliz aniversário pra Ana
deseja boa sorte pro Lucas
deseja parabéns pro edgar
deseja feliz natal pra família
lembra o Lucas de trazer o carregador
lembra a Ana da reunião
lembra o Lucas do dentista
lembra a Ana sobre a reunião
lembra o pessoal da reunião
lembra o Lucas que tem reunião
lembra pro Lucas trazer o carregador
lembra a Ana de pagar o aluguel
avisa a Ana que eu atraso
avisa o pessoal que eu atraso
avisa a galera
agradece a Ana pelo presente
agradece o Lucas
agradece ao Lucas
texta o Lucas
texta a Ana dizendo que eu atraso
tell the boss I'm late
tell the team I'm late
tell my boss I'm late
let the team know I'm late
let the boss know I'm late
let everyone know I'm late
let my wife know I'm late
remind the team to submit the report
ask the team if they are free
text the plumber I'm late
text the landlord that rent is paid
notify the team that the build broke
tell Claude I'm running late
tell Alexa I'm late
ask Claude if he can come
let Claude know I'm late
manda pro Claude que eu atraso
tell Lucas the meeting moved
tell Ana what time the meeting is
tell Ana how to get here
ask Ana what time she arrives
ask Ana how she is
ask Lucas when he arrives
ask Lucas where he is
write to the team about the delay
write to mom that I'm late
drop the team a line
ping the team on Slack
ping Lucas
dm the group
send Ana a message
send the team a message
send the team the link
reply to Ana
reply to the group
responde a Ana
diz pra Ana que eu atraso
fala pra Ana que eu atraso
conta pra Ana que eu passei
pergunta pro Lucas se ele vem
pergunta pra Ana que horas ela chega
escreve pro Lucas
envia pro Lucas o link
manda o link pro Lucas
manda pro grupo da família
manda pro Lucas a localização
Lucas, avisa ele que eu atraso
""".strip().splitlines()


@pytest.mark.parametrize("task", [t for t in MESSAGE_TASKS if t != "chama o Lucas"])
def test_the_usual_ways_to_ask_for_a_message_are_message_tasks(task):
    assert is_messaging(task)


@pytest.mark.parametrize(
    "text",
    [
        "manda " * 4000,
        "let " + "a " * 5000 + "x",
        "ask " + "Ana " * 5000,
        "pede " + "x " * 10000 + "pra",
        ", can you " * 5000,
        "tell " + "a-" * 20000,
        "write to " + "a'" * 20000,
        "lembra o " + "Lucas " * 5000,
    ],
)
def test_long_requests_are_read_quickly(text):
    t0 = time.perf_counter()
    is_messaging(text, [text])
    assert time.perf_counter() - t0 < 1.0


def test_message_words_are_whole_words():
    assert not MESSAGE_WORDS.search("redirect the replicas")


@pytest.mark.parametrize(
    "line, switches, enters",
    [
        ("click 10 10", True, False),
        ("double 10 10", True, False),
        ('open "WhatsApp"', True, False),
        ("press return", True, True),
        ("press down", True, False),
        ("press tab", True, False),
        ("press cmd+return", True, True),
        ("press cmd+v", False, True),
        ("press control+v", False, True),
        ("press control+c", False, False),
        ("press option+e", False, True),  # a dead key: it types an accent
        ("press option+n", False, True),
        ("press cmd+n", False, False),  # a new chat's search
        ("press shift+return", True, True),
        ('type "oi"', False, True),
        ('type "Lucas Vieira\\n"', True, True),  # a line break opens the first search result
        ("press cmd+a", False, False),
        ("press cmd+shift+z", False, False),
        ("press backspace", False, False),
        ("press option+left", False, False),
        ("press cmd+t", False, False),  # a new tab's address bar
        ("press cmd+f", False, False),
        ("press a", False, True),
        ("press shift+a", False, True),
        ("press space", False, True),
        # Shortcuts that move between chats, tabs or rows.
        ("press cmd+1", True, False),
        ("press cmd+]", True, False),
        ("press cmd+shift+]", True, False),
        ("press control+tab", True, False),
        ("press option+down", True, False),
        ("press cmd+w", True, False),
        ("press home", True, False),
        ("press end", True, False),
        ("press escape", True, False),
        ("press shift", False, False),
        ("scroll 10 10 0 300", False, False),
        ("wait 500", False, False),
        ("hold return", True, True),
        ("hold down", True, False),
        ("hold shift", False, False),
        ("hold mouse", True, False),
        ("hold a", False, True),
        ("hold space", False, True),
        # With shift, cmd+<letter> is another shortcut: reopen a tab, jump to a chat.
        ("press cmd+shift+t", True, False),
        ("press cmd+shift+k", True, False),
        ("press cmd+shift+a", True, False),
        ("press control+n", True, False),  # next row
        ("press control+p", True, False),
    ],
)
def test_lines_that_switch_chats_and_lines_that_type_or_send(line, switches, enters):
    cmd = parse_line(line, width=W, height=H)
    assert may_switch_chat(cmd) is switches and types_or_sends(cmd) is enters


# ------------------------------------------- keys, line breaks, search fields
@pytest.mark.parametrize("keys", ["cmd+shift+]", "cmd+]", "cmd+1", "control+tab", "home", "end"])
def test_a_shortcut_that_may_change_chats_holds_the_message_after_it(keys):
    brain, provider, backend = run([f'press {keys}\ntype "{SENT}"\npress return\ndone "sent"\n', SEND])
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 2
    assert typed(backend) == [SENT] and returns(backend) == 1
    assert f"(held: press {keys} ran first" in contexts(provider)[1]


def test_a_typed_line_break_may_open_a_search_result_and_holds_the_message_after_it():
    script = f'type "Lucas Vieira\\n"\ntype "{SENT}"\npress return\ndone "sent"\n'
    brain, provider, backend = run([script, SEND])
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 2
    assert sum(SENT in text for text in typed(backend)) == 1
    assert f'type "{SENT}" (held: type "Lucas Vieira\\n" ran first' in contexts(provider)[1]


# The app opened, its search field clicked, a name typed and Return: the
# message after Return waits for the chat it opened.
FIND_AND_SEND = (
    f'open "WhatsApp"\nclick 200 100\ntype "Lucas Vieira"\npress return\ntype "{SENT}"\npress return\ndone "sent"\n'
)


@pytest.mark.parametrize(
    "box",
    [
        {"via": "ax-focus", "role": "AXSearchField"},
        {"via": "ax-focus", "role": "AXTextField", "search": "1"},  # a one-line field named "Search ..."
    ],
)
def test_a_name_typed_in_a_search_field_runs_after_open_and_the_message_waits(box):
    brain, provider, backend = run([FIND_AND_SEND, SEND])
    as_client(brain, lambda cmd: dict(box))
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 2
    assert typed(backend) == ["Lucas Vieira", SENT] and returns(backend) == 2
    assert f'type "{SENT}" (held: press return ran first' in contexts(provider)[1]


def test_typing_by_id_into_a_search_field_runs_after_open():
    script = f'open "WhatsApp"\ntype #3 "Lucas Vieira"\npress return\ntype "{SENT}"\npress return\n'
    brain, provider, backend = run([script, SEND])
    with_table(brain)
    ran = as_client(brain)
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 2
    assert ran[:3] == ['open "WhatsApp"', 'type #3 "Lucas Vieira"', "press return"]
    assert sum(SENT in line for line in ran) == 1


def test_a_message_box_after_another_chat_may_have_opened_is_still_held():
    # The click focused a message box, but `open` ran first: whose box it is
    # was not checked. Only a search field lets typing through.
    script = f'open "WhatsApp"\nclick 640 760\ntype "{SENT}"\npress return\ndone "sent"\n'
    brain, provider, backend = run([script, SEND])
    as_client(brain, lambda cmd: {"via": "ax-focus", "role": "AXTextArea"})
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 2 and typed(backend) == [SENT]
    assert f'type "{SENT}" (held: open "WhatsApp" ran first' in contexts(provider)[1]


# Slack and Discord name a message box after its channel or person; a chat's
# name can reach the label too. None of these is a search field.
COMPOSER_LABELS = [
    "Message #research",
    "Message #procurement",
    "Message #user-research",
    "Mensagem para Pesquisa de Campo",
    "Message @buscape",
]


@pytest.mark.parametrize("label", COMPOSER_LABELS)
def test_a_message_box_named_after_a_search_word_is_no_search_field(label):
    from freefall.server.dispatch import _observed

    task = f"manda no Slack pro time de compras: {SENT}"
    script = f'click 200 300\nclick 640 760\ntype "{SENT}"\npress return\ndone "sent"\n'
    brain, provider, backend = run([script, SEND])

    def client(cmd):
        # What the macOS client reports for each click, through the server's sink.
        raw = {"via": "ax-focus", "role": "AXTextArea", "label": label} if cmd.args["y"] > 500 else {"via": "ax-press"}
        return _observed({"observed": raw})

    as_client(brain, client)
    result = asyncio.run(brain.run(task))
    assert result.status == "done" and result.turns == 2
    assert typed(backend) == [SENT] and returns(backend) == 1
    assert f'type "{SENT}" (held: click 200 300 ran first' in contexts(provider)[1]


def test_typing_by_id_into_a_message_box_named_after_research_after_a_row_click_is_held():
    box = dict(BOX, placeholder="Message #user-research")
    script = f'click 200 300\ntype #2 "{SENT}"\npress return\ndone "sent"\n'
    brain, provider, backend = run([script, SEND])
    store = ElementStore()
    store.put(parse_table(dict(table="t1", frame_seq=1 << 20, frame=[W, H], elements=[ROW, box])))
    brain.elements = store
    ran = as_client(brain)
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 2
    assert ran.count("press return") == 1 and sum(SENT in line for line in ran) == 1


@pytest.mark.parametrize(
    "role, names, expected",
    [
        ("AXSearchField", [], True),
        ("AXSearchField", ["Message #research"], True),  # the role says so
        ("AXTextField", ["Search or start a new chat"], True),
        ("AXTextField", ["Pesquisar ou começar uma nova conversa"], True),
        ("AXTextField", ["search-input"], True),
        ("AXComboBox", ["Buscar"], True),
        ("AXTextArea", ["Search or start a new chat"], False),  # a text area never is
        ("AXTextField", ["Message #research"], False),
        ("AXTextField", ["Search", "Message @buscape"], False),  # one name speaks of a message
        ("AXTextField", ["Type a message", "search"], False),
        ("AXTextField", ["Mensagem para Pesquisa de Campo"], False),
        ("AXTextField", ["Research notes"], False),  # does not start with the word
        ("AXTextField", ["Search"], True),
        ("AXTextField", ["Pesquisar"], True),
        ("AXTextField", ["Search or start new chat"], True),
        ("AXTextField", ["searchField"], True),
        ("AXTextField", ["Search (⌘K)"], True),
        # The word must stand alone: names of people, groups and other fields.
        ("AXTextField", ["Busca Pé"], False),
        ("AXTextField", ["Procurador Silva"], False),
        ("AXTextField", ["Pesquisa de Campo"], False),
        ("AXTextField", ["Searching for Lucas"], False),
        ("AXTextField", ["Procurar destinatário"], False),
        ("AXTextField", [], False),
        ("AXButton", ["Search"], False),
        (None, ["Search"], False),
    ],
)
def test_what_counts_as_a_search_field(role, names, expected):
    assert is_search_field(role, names) is expected
    if role is not None:
        assert _observed_flag(role, names) is expected


@pytest.mark.parametrize(
    "el, expected",
    [
        (dict(role="AXTextField", placeholder="Search"), "search"),
        (dict(role="AXTextField", help="Search"), "text"),  # a tooltip is not the field's name
        (dict(role="AXTextField", ancestor="Search"), "text"),  # nor is a named group around it
        (dict(role="AXTextField", title="Pesquisar", help="Message Lucas"), "search"),
        (dict(role="AXTextArea", title="Search"), "text"),
        (dict(role="AXRow", title="Search"), None),
    ],
)
def test_a_field_is_a_search_field_by_its_own_names_in_the_table_and_the_sink_alike(el, expected):
    from freefall.server.dispatch import _observed

    assert field_kind(el) == expected
    if expected is not None:
        sink = _observed({"observed": {"via": "ax-focus", **el}})
        assert (sink.get("search") == "1") is (expected == "search")


def test_a_switcher_shortcut_then_a_name_and_return_holds_the_message():
    # Slack's or Discord's cmd+k: the name runs, Return opens a chat, the message waits.
    script = f'press cmd+k\ntype "Lucas Vieira"\npress return\ntype "{SENT}"\npress return\n'
    brain, provider, backend = run([script, SEND])
    result = asyncio.run(brain.run(TASK))
    assert result.status == "done" and result.turns == 2
    assert typed(backend) == ["Lucas Vieira", SENT] and returns(backend) == 2
    assert f'type "{SENT}" (held: press return ran first' in contexts(provider)[1]


def _observed_flag(role, names):
    from freefall.server.dispatch import _observed

    raw = {"via": "ax-focus", "role": role, **dict(zip(("title", "label", "id"), names))}
    return _observed({"observed": raw}).get("search") == "1"


def test_return_in_a_message_box_after_open_is_held():
    script = 'open "WhatsApp"\nclick 640 760\npress return\n'
    brain, provider, backend = run([script, 'done "opened"\n'])
    as_client(brain, lambda cmd: {"via": "ax-focus", "role": "AXTextArea"})
    asyncio.run(brain.run(TASK))
    assert returns(backend) == 0 and 'press return (held: open "WhatsApp" ran first' in contexts(provider)[1]


@pytest.mark.parametrize(
    "task",
    [
        "avisa o Lucas Vieira que chego às 10",
        "fala pro Lucas Vieira no whats que chego às 10",
        "diz pro Lucas Vieira que chego às 10",
        "manda o link do vídeo pro grupo da família",
        "text Lucas Vieira that I'm late",
    ],
)
def test_said_the_usual_ways_a_message_still_waits_for_a_look_at_the_chat(task):
    brain, provider, backend = run([CLICK_AND_SEND + 'done "sent"\n', SEND])
    result = asyncio.run(brain.run(task))
    assert result.status == "done" and result.turns == 2 and typed(backend) == [SENT]


def test_a_search_for_football_teams_is_not_a_message():
    script = 'click 640 120\ntype "football teams"\npress return\ndone "searched"\n'
    brain, provider, backend = run([script])
    result = asyncio.run(brain.run("search for the best football teams in Brave"))
    assert result.status == "done" and result.turns == 1 and typed(backend) == ["football teams"]


# ------------------------------------------------- the server sink's result
class Session:
    """The parts of server.session.Session that WireSink.execute uses."""

    def __init__(self, brain, reply):
        self.mode, self.local, self.cmd_id = "background", False, "c_000000000001"
        self.clock, self.ring = brain.clock, brain.ring
        self.acted, self.action_times = [], []
        self.reply = reply

    def validate_mode(self, mode):
        pass

    async def label(self, value):
        pass

    async def request(self, key, kind, timeout, **data):
        return self.reply


def test_the_sink_keeps_only_how_the_client_ran_a_line_and_the_role():
    from freefall.server.dispatch import WireSink

    brain, _, _ = run([SEND])
    reply = {
        "ok": True,
        "at": 1.0,
        "observed": {"via": "ax-focus", "role": "AXTextArea", "title": "Lucas Vieira", "value": "draft"},
    }
    sink = WireSink(Session(brain, reply))
    res = asyncio.run(sink.execute(parse_line("click 10 10", width=W, height=H), brain.ring.newest()))
    assert res.error is None and res.observed == {"via": "ax-focus", "role": "AXTextArea"}
    # A search field is named by a flag, never by its name.
    search = {"ok": True, "observed": {"via": "ax-focus", "role": "AXTextField", "label": "Pesquisar ou começar"}}
    res = asyncio.run(
        WireSink(Session(brain, search)).execute(parse_line("click 10 10", width=W, height=H), brain.ring.newest())
    )
    assert res.observed == {"via": "ax-focus", "role": "AXTextField", "search": "1"}
    draft = {"ok": True, "observed": {"via": "ax-insert", "role": "AXTextArea", "value": "search for it"}}
    res = asyncio.run(
        WireSink(Session(brain, draft)).execute(parse_line('type "x"', width=W, height=H), brain.ring.newest())
    )
    assert res.observed == {"via": "ax-insert", "role": "AXTextArea"}
    for odd in (None, "x", {"via": 3}, {"observed": []}):
        sink = WireSink(Session(brain, {"ok": True, "observed": odd}))
        res = asyncio.run(sink.execute(parse_line("click 10 10", width=W, height=H), brain.ring.newest()))
        assert res.error is None and res.observed == {}


# ------------------------------------------------------------ in a session
def test_in_a_session_held_lines_never_reach_the_app_and_the_task_goes_on(monkeypatch):
    """The app is the client: the held lines get no command id and are never
    sent, the task is not stopped, and the next turn types once."""
    from freefall.providers.fake import FakeProvider
    from test_elements import client
    from test_server import send

    monkeypatch.setenv("FREEFALL_FAKE_ANSWERS", json.dumps({"risk": 0.4, "step_done": 1.0}))
    planner = FakeProvider(script=[f'click 20 30\ntype "{SENT}"\npress return\n', SEND])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    ran, asked = [], []

    async def go():
        async with client(decider="fake") as (ws, _):
            await send(ws, "input.text.append", text=TASK)
            async with asyncio.timeout(8):
                while True:
                    event = json.loads(await ws.recv())
                    kind, data = event["type"], event["data"]
                    if kind == "computer.commands":
                        for c in data["cmds"]:
                            ran.append(c["line"])
                            result = dict(cmd_id=c["cmd_id"], at=1, ok=True)
                            await send(ws, "computer.command.results", results=[result])
                    elif kind == "confirm.request":
                        asked.append(data["summary"])
                        # The user lets the message be typed and declines the send.
                        approved = not data["summary"].startswith("press return")
                        await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=approved)
                    elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                        return

    asyncio.run(go())
    assert len(planner.calls) == 2
    assert "(held: click 20 30 ran first" in planner.calls[1]["messages"][1].content
    # Only the click went out in the first turn; the message once, in the second.
    assert ran == ["click 20 30", 'note "chat: Lucas Vieira"', f'type "{SENT}"']
    assert sum(a.startswith("press return") for a in asked) == 1
