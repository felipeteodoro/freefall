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
| `fix/computer-use-text-replies` | problema 6 (1ª versão) | substituído pela v2 |
| `fix/background-focus-gate` | problema 3 (1ª versão) | substituído pela v2 |
| `integrate/upstream-prs-r2` | 9 PRs do projeto original aprovados na rodada 2 | revisado ("ship"), no `felipe/dev` |
| `fix/brain-followups` | resposta cortada, modo emprestado, texto digitado no histórico | revisado ("ship"), no `felipe/dev` |
| `fix/computer-use-text-replies-v2` | problema 6, refeito | revisado ("ship"), no `felipe/dev` |
| `fix/message-target-check` | problema 4: confere a conversa antes de digitar | revisado ("ship"), no `felipe/dev` |
| `fix/mic-followups` | microfone: troca de perfil do AirPods | revisado ("ship"), no `felipe/dev` |
| `fix/background-focus-gate-v2` | problema 3, refeito | revisado ("ship"), no `felipe/dev` |
| `fix/message-target-followups` | ajustes menores do problema 4 | conferido, no `felipe/dev` |

## Rodada 3: resultado (16/12, noite)

**Entrou no `felipe/dev`** (suíte Python completa fora do sandbox depois de cada merge; a última deu 3517 passando, 35 pulados, nenhuma falha; ruff limpo):

- **9 PRs do projeto original** (#261, #629, #494, #438, #782, #665, #653, #690 e #495), um commit por PR. O #665 precisou de merge manual no filtro em Rust; os testes em Rust não rodaram (não há `cargo` neste Mac).
- **Cérebro:**
  - uma resposta cortada do Gemini (qualquer motivo de fim diferente de STOP) perde só a linha incompleta, e a tarefa continua;
  - uma tarefa com resposta cortada não é dada como concluída antes da hora;
  - o modo emprestado fica preso à tarefa e volta mesmo se ela for parada cedo;
  - o texto digitado não fica no histórico de tarefas que não terminaram.
- **Computer Use (problema 6):** uma resposta que imita comandos em texto não é falada. O modelo recebe um aviso para agir pelas funções e, se repetir, a tarefa falha. Fala citada ou relatada ("A Ana escreveu: ...") e pedidos ao usuário (escanear o QR code) continuam sendo respostas. A instrução "aja só pelas funções" vai só ao planejador, nunca no modo Guide.
- **Contato certo (problema 4):** numa tarefa de mensagem, depois de um clique ou tecla que pode trocar de conversa, digitar e enviar ficam para o turno seguinte, depois que o planejador olha o cabeçalho da conversa. Um campo de busca de verdade não segura a digitação; caixas de mensagem com nome de canal ("Message #research") contam como caixa de mensagem. Custo: um turno a mais por mensagem quando o app não informa onde está o foco.
- **Ajustes do contato certo** (`fix/message-target-followups`): só os nomes do próprio campo contam (título, rótulo, placeholder, id), da mesma forma no cérebro e no app; a palavra de busca precisa vir sozinha ("Busca Pé" e "Pesquisa de Campo" não são campos de busca); mais jeitos de pedir mensagem ("pede pro edgar...", "lembra a Ana da reunião", "let the team know", "agradece a Ana", "texta o Lucas") e menos falsos positivos ("pede um Uber pra casa", "ask ChatGPT to..."). Numa lista de 92 pedidos reais, nenhum deixou de ser reconhecido e 14 passaram a ser; só "chama o Lucas" (pode ser ligação) fica de fora.

- **Microfone** (`fix/mic-followups`): o orçamento de reconstruções zera a cada aperto; a leitura em 0 Hz (troca de perfil do Bluetooth) espera sem travar a tela, relendo o hardware por um motor novo, e desiste com "Microphone unavailable" depois de 10 s (3 s no início); o motor antigo só é fechado depois de o novo ler um formato válido; buffers atrasados não vazam para depois do fim da fala nem para o próximo aperto; soltar a tecla antes de o microfone ficar pronto mostra "Microphone was not ready" sem mandar nada ao cérebro. Testes Swift fora do sandbox: Core 268, Client 204, App 49, todos passando.

- **Confirmações (problema 3)** (`fix/background-focus-gate-v2`): o Return na barra de endereço do navegador (e em campos de busca fora de páginas) não pede mais confirmação nem para a tarefa. Return numa caixa de várias linhas (WhatsApp, Messages, Slack) ou em qualquer campo dentro de uma página sempre pede, mesmo se o pedido for dividido em vários turnos; Return junto de outra tecla (shift, tab) também pede. Depois de uma confirmação sem resposta, toda linha arriscada pergunta de novo, e a segunda sem resposta para a tarefa. O app passou a informar ao cérebro se o foco está dentro de uma página (`ax_focus.web`, no protocolo e nos tipos Rust). A confirmação mostra o nome do elemento como texto do app, e o planejador não vê esse nome numa linha negada.

**App instalado:** `~/Applications/Freefall.app` é o build do `felipe/dev` 41c4d7e (rodada 3), com a assinatura local estável "Freefall Local Signing" (`app/scripts/local-identity.sh`). Os próximos builds assinados com ela mantêm as permissões do macOS. Na troca da assinatura ad-hoc para a estável, as permissões antigas deixam de valer (o `tccd` registra "Failed to match existing code requirement"): é preciso remover o Freefall de Gravação de Tela, Acessibilidade, Monitoramento de Entrada e Microfone e liberar de novo. O original está em `backup/Freefall-0.2.0-original.zip`.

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

## Próximos passos (atualizado 16/12, noite)

1. Build do app com a rodada 3 e teste no Mac: AirPods (apertar várias vezes seguidas, tirar e pôr os fones), WhatsApp (mensagem para o Lucas Vieira) e Brave (aba nova com URL e Return).
2. Assinatura local estável: Felipe aprovou. A identidade "Freefall Local Signing" está no keychain próprio `freefall-signing` (só neste Mac); o app é assinado com ela e o cérebro dentro dele continua ad-hoc. Depois de liberar as permissões uma vez, os próximos builds as mantêm.
3. Depois:
   - o cliente macOS mandar o `subrole` do foco (campos de busca nativos aparecem como AXTextField com subrole AXSearchField);
   - Windows e Rust: caixas de várias linhas aparecem como "field" e o Return ainda passa pela nota do avaliador;
   - itens "talvez" da triagem: #392 (manter o `brain.log`), #353, #417, #479.
