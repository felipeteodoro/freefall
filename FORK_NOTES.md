# Notas do fork (felipeteodoro/freefall)

Fork de `walidboulanouar/freefall` para corrigir o que atrapalha o uso diário
no Mac mini do Felipe (16 GB, sem microfone embutido, AirPods Max como único
microfone, planejador Gemini, modo Background, voz em português via Whisper
local). Atualizado a cada rodada de trabalho.

## Branches

| Branch | O que é | Estado |
|---|---|---|
| `main` | igual ao `main` do projeto original (b015caa) | intocado |
| `felipe/dev` | integração do fork: só entra o que passou em revisão e testes | **use este** |
| `fix/mic-hardware-format` | correção do microfone em 24 kHz (problema 1) | revisado ("ship"), no `felipe/dev` |
| `integrate/upstream-prs` | 8 PRs do projeto original aprovados na triagem | revisado ("ship"), no `felipe/dev` |
| `fix/background-replan-loop` | problema 2: para de repetir os mesmos passos | revisado ("ship"), no `felipe/dev` |
| `fix/context-and-mode` | problemas 5 e 7: contexto velho e modo emprestado | revisado ("ship"), no `felipe/dev` |
| `fix/computer-use-text-replies` | problema 6 | revisor pediu ajustes: refeito na rodada 3 |
| `fix/background-focus-gate` | problema 3 | revisor pediu ajustes (um deles de segurança): refeito na rodada 3 |

## Rodada 2: resultado (16/12, ~04:15)

**Correções que entraram no `felipe/dev`** (testes fora do sandbox depois do merge: Python 3086 passando e 35 pulados, nenhuma falha; Swift 471/471; ruff limpo):

- **Loop no Background (problema 2).** Causa confirmada no código: uma tela real sempre muda (cursor, caret), então a trava antiga contra repetição nunca disparava. Agora o mesmo bloco de comandos (por exemplo ⌘T, digitar a URL, Return) roda no máximo duas vezes. Na terceira, a tarefa para e pergunta. No Background, o planejador também é avisado de que a janela pode estar escondida e que tecla aceita não é sinal de falha.
- **Modo trocado (problema 7).** Um `run_task` com modo agora só "empresta" o modo para aquela tarefa e devolve no fim, de qualquer jeito que ela termine. Descoberta: o app nunca gravava o modo. Era a sessão do cérebro que ficava em dry-run, e por isso nada acontecia na tela.
- **Contexto velho (problema 5).** As tarefas anteriores vão marcadas com como terminaram (concluída, parada, falhou, inacabada), e o planejador é instruído a nunca continuar nem redigitar algo delas. Isso é uma mitigação: o app ainda manda o texto cru dos pedidos na memória. O resto vai na rodada 3.

**Correções que voltaram para ajuste:**

- **Computer Use (problema 6):** confundiria frases como "estou esperando você escanear o QR code" com uma ação escrita em texto.
- **Confirmações (problema 3):** a causa foi achada (o cérebro descartava o foco reportado pelo app depois de cada comando, e o app lia o foco do app errado no Background). Mas a correção deixaria o Return passar sozinho em caixas de mensagem (WhatsApp, Messages, Slack), onde Return *envia*. Isso foi recusado e está sendo refeito para valer só em barra de endereço e campos de busca.

**Triagem dos 299 PRs restantes:** os 3 leitores cobriram todos.

- Descartados por não se aplicarem a um Mac com Gemini:
  - cerca de 90 PRs de Windows ou Linux;
  - benchmarks;
  - provedores de terceiros;
  - recursos só do Live;
  - localizações;
  - PRs que já estão no `main`.
- **Aprovados para integrar** (rodada 3):
  - #261 (apaga formatos de credencial dos logs);
  - #629 (risco: ignora caracteres invisíveis);
  - #494 (tamanho mínimo da cópia da tela);
  - #438 (espera o primeiro quadro antes de responder ao MCP);
  - #782 (rejeita `type` incompleto);
  - #665 (bloqueia scripts baixados rodados por Python, Node etc.);
  - #653 (MCP: respostas vazias do controle);
  - #690 (registra o fim da tarefa uma vez só).
- **Talvez:**
  - #495 (Esc duplo durante a checagem de conclusão);
  - #479 (endurece o servidor MCP, mas adiciona um caminho TCP no Windows);
  - #392 (mantém o `brain.log` entre reinícios: útil para diagnosticar);
  - #353 (cérebro roda em `~/.freefall` em vez de `/`);
  - #417 (`rm -r -f` com flags separadas);
  - #319, #204, #475, #582, #461, #775, #683, #852.
- **Recusados por segurança** (cerca de 48):
  - dependabot, CI e instaladores;
  - mudanças no atualizador (`update.py`, `UpdateController`);
  - novos endpoints (OpenRouter, Mistral, DevTools/CDP, UI-TARS);
  - pareamento com celular (#670, #673);
  - senhas no Keychain (#646);
  - URL scheme `freefall://` (#393);
  - localização chinesa que troca o Keychain por arquivo de chave (#798);
  - clientes Windows que lançam processos.

## Rodada 1: resultado (16/12, ~03:15)

- **Microfone:** um engine novo a cada gravação, o tap no formato real do hardware (24 kHz no AirPods), recusa formatos impossíveis com um erro Swift em vez de travar, e trata a troca de perfil do Bluetooth no meio da fala. O revisor confirmou que o log "Format mismatch: input hw 24000, client 48000" bate com a causa.
- **8 PRs integrados**, um commit cada (`Apply upstream PR #N`). O revisor de segurança comparou cada commit com o PR original linha por linha: nada de rede, telemetria, chaves ou CI.
- **Testes no `felipe/dev`** (fora do sandbox): Swift 471/471 passando; Python suíte completa passando (`pytest -x`, código de saída 0).
- **Pendências apontadas pelos revisores** (para a rodada 3):
  - nenhum teste pega a linha exata do fix do mic (mutação passou);
  - interfaces multicanal com layout "Unknown" podem perder o mapeamento de canal;
  - a troca de perfil no meio da fala desiste rápido demais (sem nova tentativa);
  - o #770 transforma uma resposta cortada do Gemini em erro que encerra a tarefa (com `max_tokens` 600 isso pode acontecer); melhor descartar só a linha cortada;
  - o #812 não tem expiração para "app aberto pendente".

## Problemas observados (16/12/2026)

1. **Microfone:** o AirPods Max grava em 24 kHz (perfil de chamada do Bluetooth). O app instala o tap com um formato antigo de 48 kHz, o AVAudioEngine recusa ("Format mismatch") e nada é gravado. Intermitente.
2. **Loop no Background:** depois do Return, o planejador olha uma tela em que o Brave está atrás de outras janelas, não vê a página mudar e repete ⌘T, digitar e Return de 3 a 4 vezes.
3. **Confirmações:** no Background, Return e texto com espaço pedem confirmação ("the focused element is unknown"). Sem clicar em Now a tempo, a linha é negada e a tarefa inteira para.
4. **Alvo errado:** clicou no contato errado do WhatsApp por coordenada de pixel.
5. **Contexto velho:** o histórico de tarefas (6 tarefas, 30 min) e o `~/.freefall/memory.json` vão em todo pedido. O modelo reaproveitou o texto de um pedido antigo inacabado.
6. **Gemini Computer Use:** o `gemini-4-neon` respondeu em texto imitando comandos. Viraram `say`, nada rodou e a tarefa foi marcada como concluída.
7. **Modo trocado:** `run_task` com `mode=dry-run` pelo MCP muda o modo da sessão para sempre, e o app salva isso.

## Rodada 1: triagem de PRs abertos (278 de 577)

Cinco leitores (só leitura, nenhum código de PR executado) passaram pelos PRs
cujos títulos tocam nesses problemas. Os outros 299 ficam para a rodada 2.

### Aprovados para integrar ("apply")

| PR | Tema | Problemas |
|---|---|---|
| #812 | Corrige o roteamento de teclas no Background depois de abrir um app | 2, 4 |
| #770 | Rejeita respostas HTTP cortadas do Gemini antes do último fragmento | geral |
| #819 | Limpa o histórico do planejador quando a sessão muda de modo | 5, 7 |
| #817 | Atualiza referências de elementos quando uma janela se move | 4 |
| #740 | Dicas de grade do planejador no controle certo, até o último pixel | 4 |
| #700 | Mantém perguntas do Gemini Computer Use inteiras entre partes do stream | 6 |
| #805 | Restaura o modelo escolhido ao trocar de provedor no macOS | geral |
| #692 | Evita buscas de rótulos e alvos vazios desnecessárias no Live | 4 |

### Talvez (vale olhar de perto depois)

#199 (engine novo por gravação, parecido com o nosso fix), #451, #802, #772 (microfone);
#625 (Return no Background em navegadores), #289, #328, #696 (confirmações e foco);
#216, #809 (verificar digitação, modelo reserva); #477, #781 (estado da tela no planejador);
#222, #259, #283 (alvos e marcações); #248, #232 (Gemini).

### Recusados por segurança

#668, #688, #602 (dependências, scripts de release e DMG); #743 (título de benchmark, mas 36 mil
linhas mexendo em CI e Makefile); #110 (troca a identidade de assinatura); #186 (áudio pode sair
do Mac sem a checagem de loopback); #254, #444, #546, #641, #170, #682 (novos endpoints de rede);
#826, #483 (instaladores grandes); #728, #666 (novos clientes ou serviços de rede); #841, #791
(provedores que rodam processos externos); #648 (lê credenciais do Keychain); #687 (mexe na
verificação TLS); #380, #277, #242, #84, #799 (dependências); #447 (script que roda pkill);
#190 (reescreve o HTTP compartilhado); #115, #295.

### Sem PR que resolva

- **Problema 1:** nenhum PR corrige os 24 kHz. Corrigido por nós em `fix/mic-hardware-format`.
- **Problemas 2 e 5:** o `main` já tem uma trava contra passos repetidos (`loop.py`); nenhum PR resolve o caso da janela coberta.
- **Problema 6:** nenhum PR trata a resposta em texto do Computer Use.

## Próximos passos (atualizado 16/12, 09:40)

A rodada 3 estava pronta às 04:14, mas não rodou: a sessão do Claude Code ficou
congelada das ~04:50 às 09:37 (provavelmente o Mac/app pausou com a tela apagada).
O roteiro dela está guardado e pode ser relançado como está:

1. **Problema 6 (Computer Use), v2:** aplicar os pontos do revisor. Não marcar
   como ação frases que falam com o usuário ("estou esperando você..."), contar só
   linhas que são comandos de verdade, e mandar ao modelo de Computer Use uma
   instrução própria de "aja só por funções".
2. **Problema 3 (confirmações), v2:**
   - tipos Rust do protocolo;
   - um contador separado para confirmações sem resposta;
   - liberar o Return automático **só** em barra de endereço e campos de busca;
     caixas de mensagem continuam pedindo;
   - não mostrar URLs cruas no motivo de parada.
3. **Microfone, follow-ups:**
   - um teste que pega a linha exata do fix;
   - interfaces multicanal com layout "Unknown";
   - reconstrução do tap mais tolerante;
   - uma nova tentativa quando o `engine.start()` falha na troca de perfil do Bluetooth.
4. **Cérebro:**
   - resposta cortada do Gemini (#770): descartar só a última linha incompleta,
     em vez de encerrar a tarefa;
   - restaurar o modo emprestado mesmo se a tarefa for cancelada antes de começar;
   - tirar texto digitado do histórico de tarefas que não terminaram.
5. **Problema 4 (contato errado):** antes de digitar e enviar num app de
   mensagens, conferir que a conversa aberta é a do destinatário pedido.
6. **Integrar os PRs aprovados na rodada 2:** #261, #629, #494, #438, #782, #665,
   #653 e #690, mais o #495 se aplicar limpo.
7. **Build do app** do `felipe/dev` numa pasta separada (`app/build/`), sem
   substituir o `~/Applications/Freefall.app`. Como a assinatura é ad-hoc, o
   macOS vai pedir de novo as permissões (Microfone, Gravação de Tela,
   Acessibilidade, Monitoramento de Entrada). Alternativa: `FREEFALL_LOCAL_SIGN=1`,
   que cria uma identidade local estável para as permissões sobreviverem a
   rebuilds. Isso cria um keychain próprio, então fica a critério do Felipe.
