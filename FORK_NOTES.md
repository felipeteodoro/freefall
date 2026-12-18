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
| `fix/verify-before-done` | rodada 4: olhar a tela antes de aceitar "pronto" | revisado ("ship" com ajustes, feitos), no `felipe/dev` |
| `fix/background-hidden-target` | rodada 4: Background recusa clique em janela coberta | revisado ("ship" com ajustes, feitos), no `felipe/dev` |
| `fix/drawing-tips-and-voice-vocab` | rodada 4: dicas do Excalidraw e nomes de apps para o whisper local | revisado ("ship" com ajustes, feitos), no `felipe/dev` |
| `fix/input-permission-check` | sem Acessibilidade, recusar a entrada e dizer o que ligar | revisado ("ship" com ajustes, feitos), no `felipe/dev` |
| `merge/upstream-v0.3.0` | versão oficial 0.3.0 (301ada2) juntada ao fork | revisado (fusão correta; 2 ajustes do microfone, feitos), no `felipe/dev` |
| `fix/look-after-open` | abrir um link e dizer "pronto" na mesma resposta ganha uma olhada na tela | testado, no `felipe/dev` |
| `feat/whole-screen-elements` | PR #1820 do projeto original (lista de elementos no modo tela inteira), com ajustes do fork | revisado (4 erros achados, corrigidos), no `felipe/dev` |

## Clique no YouTube pelo Background: lista de elementos na tela inteira (18/12, madrugada)

**O que aconteceu:** no teste das 23:46 ("Open Brave and go to youtube.com and play Fate of Ophelia", Background), o Freefall abriu a busca do YouTube no Brave e olhou a tela antes do "pronto" (correção anterior funcionando), mas o vídeo não tocou. Os cliques foram por coordenada (`click 742 112`), mandados ao processo do Brave (`pid-events`), e a página não reagiu. No histórico inteiro, nenhum clique no Brave saiu como `ax-press`: no Background sem modo Privado o app não manda ao modelo a lista de botões e links (`ax.elements`), então o modelo chuta pixels (problema #1726 do projeto original). Na última tentativa ele clicou de novo e disse "pronto" sem outra olhada (a olhada é uma por tarefa).

**Correção** (`feat/whole-screen-elements`, juntada ao `felipe/dev`): o PR #1820 do projeto original (de pragnakalpdev23, ainda aberto lá) manda a lista também na tela inteira, do app em que o Freefall trabalha. O contexto diz de que app é a lista e, se ele estiver atrás de outro, que não é para abrir de novo; o modelo age com `press #N`, que no navegador é um AXPress no link, sem depender do clique chegar à página. Ajustes do fork sobre o PR:
- a acessibilidade das páginas (AXManualAccessibility) liga pelo mecanismo que o app já tinha (`SecureFieldMask`): vale para Brave, Chrome e outros Chromium além do Electron, e é desligada ao fechar a sessão (o PR ligava em qualquer app e nunca desligava);
- revisão independente achou 4 erros, corrigidos: no Drive a lista ficava presa num app antigo (agora só o Background sem app alvo lê o app de trabalho; Drive lê o app da frente); o clique de reserva de `press #N` podia cair na janela de outro app (agora é recusado com `off_target_element`); a checagem de segurança, a de chat, as gravações e o `point` usavam elementos do app escondido para cliques por pixel (agora ignoram a lista quando o app dela não está na frente); e o WhatsApp na frente deixava de contar como tarefa de mensagem (agora conta);
- sem o limite de 30 s do PR: a lista segue o app que recebe as teclas, até o usuário trocar de app.

**Privacidade:** nomes e valores curtos (até 120 caracteres) dos controles do app de trabalho vão para o modelo mesmo com ele atrás de outras janelas. Campos de senha continuam fora.

**Testes:** Python 5931 passando, 44 pulados, 3 falhas esperadas; ruff limpo; Swift Core 320, Client 374, App 115. **Não testado ao vivo** se o Brave expõe os links do YouTube na lista (a sessão do Claude não tem Acessibilidade para conferir): falta o Felipe testar.

## Abrir link e dizer "pronto" (17/12, noite)

**O que aconteceu:** no teste das 20:55 ("Dá play em Fate of Ophelia", Background), o Freefall tentou `open "Spotify"`, que falhou porque o app do Spotify não está instalado; abriu então a busca do Spotify Web no Brave, esperou 3 s e escreveu `done "Opened Spotify search for Fate of Ophelia"` na mesma resposta, sem tocar nada. O "olhar antes do pronto" da rodada 4 só valia para clique, arrasto, digitação, tecla e rolagem; `open` ficava de fora. Nas duas tentativas antes, o whisper ouviu o nome da música como "Most of Lights" e "Feito a seu filha"; o Freefall pediu esclarecimento nas duas, sem chutar.

**Correção** (`fix/look-after-open`): um `open` de link (com `https://`, `mailto:` ou domínio sem esquema, do jeito que o `open` lê) entra na olhada: o "pronto" fica segurado e o modelo ganha um turno com a tela nova (uma vez por tarefa, como antes). `open` de app continua com a checagem própria (#86: o app aberto tem de estar na frente), sem turno a mais. Suíte Python: 5927 passando, 44 pulados, 3 falhas esperadas; ruff limpo.

## Versão oficial 0.3.0 juntada (17/12, noite)

O projeto original lançou a 0.3.0 em 17/12 (14 commits desde o nosso ponto de partida; 393 arquivos). A fusão (`merge/upstream-v0.3.0`, juntada ao `felipe/dev`) teve conflito em 24 arquivos, cerca de 50 trechos, quase todos no núcleo do cérebro (`loop.py`, `session.py`, `gate.py`) e no app (`AppState.swift`, `Audio.swift`, `ClientSession.swift`). Regra usada: manter o comportamento dos dois lados; quando os dois corrigiram a mesma coisa, ficar com uma solução só.

**O que veio da 0.3.0:** voz Live full-duplex (opcional), escolha automática do melhor modelo no primeiro uso (o modelo escolhido pelo usuário sempre vale), login com o plano do ChatGPT, push-to-talk que usa um modelo de voz do próprio Mac quando a transcrição falha, aviso "No microphone audio" quando o microfone fica mudo, Return em campo de chat ou texto pedindo confirmação, a confirmação que nunca se aprova sozinha (ignora aprovações no primeiro meio segundo), campos de busca enviados como `AXSearchField`, e os PRs que tínhamos aplicado antes e que agora vieram na versão oficial (a regra do #665 no gate, por exemplo).

**Decisões onde os dois lados mexeram:**
- **Microfone:** ficou o nosso `MicStreamer` inteiro (24 kHz, espera do 0 Hz na troca de perfil do AirPods, "Microphone was not ready", "Microphone unavailable"); da 0.3.0 entraram o aviso de microfone mudo e o microfone falso dos testes. A queda para o formato do nó quando o hardware lê 0 Hz, da 0.3.0, foi descartada: é o que quebra o AirPods.
- **Modelo por provedor:** o último modelo usado com cada provedor (PR #805, que a 0.3.0 não trouxe) continua; sem histórico, vale a escolha do benchmark da 0.3.0.
- **Return e espaço:** uma regra só (`focus_floor`). Base nossa; da 0.3.0 entraram o Return num editor de texto conhecido (nova linha sem perguntar) e a regra da tabela de elementos (campo de uma linha pergunta, menos busca e barra de endereço). A barra de endereço é reconhecida pelo nome em inglês ("Address and search bar"); o Mac do Felipe está em inglês, então o Brave dele passa. Em português o Brave a chama de "Barra de endereço e de pesquisa".
- **Resposta cortada:** um caminho só, o nosso (`ReplyCutOff`), agora também para Anthropic, OpenAI e Vercel quando param no limite de tokens. Resposta sem nenhum texto encerra a tarefa com "the planner returned no text" (como na 0.3.0), em vez de tentar de novo.
- **Acessibilidade:** a checagem da 0.3.0 no app (pedido digitado ou falado) e a nossa no executor (`no_input_permission`, que pega pedidos pelo MCP e a permissão perdida no meio) ficaram as duas; a frase agora usa o nome que o macOS dá à permissão.

**Revisão independente:** fusão correta. Dois achados no microfone, corrigidos (`2fe88f8`): na troca de perfil do AirPods o aviso "No microphone audio" aparecia por engano (agora o vigia recomeça enquanto o microfone espera) e uma corrida rara entre o último pedaço de áudio e o soltar da tecla (agora sob a mesma trava).

**Testes:** Python 5919 passando, 44 pulados, 3 falhas esperadas; Swift Core 320, Client 369, App 115, todos passando; ruff limpo. As 3 falhas esperadas (`tests/test_lines_parity_fixture.py`) comparam com o leitor de comandos em Rust da 0.3.0 (usado só no Windows e Linux), que ainda não tem os PRs #740, #782 e #494 que aplicamos. O teste `insertGoesToTheBrainThenRunsInTheDryRunExecutor` espera no máximo 1 s e falhou uma vez sob carga; passou ao repetir.

## Acessibilidade desligada (17/12, tarde)

**O que aconteceu:** no teste da rodada 4 (17/12, 13:22), o Freefall "desenhava", mas só o ponteiro do próprio app se mexia. O registro de permissões do macOS (`/Library/Application Support/com.apple.TCC/TCC.db`) mostrava a Acessibilidade do Freefall **desligada** desde o reset de 16/12, 21:15, com a Gravação de Tela ligada. Sem Acessibilidade, o macOS descarta todo clique, tecla e arrasto que o app manda, sem erro; o executor respondia "Dragged" e o modelo seguiu desenhando no vazio por 10 turnos. Os testes do Excalidraw da rodada 3 (16/12, 21:16 a 21:19) também rodaram assim, então as causas listadas na rodada 4 foram só parte do problema. O Felipe ligou a Acessibilidade às 13:27.

**Correção** (`fix/input-permission-check`):
- o executor do macOS confere a permissão antes de cada linha que manda entrada (Drive e Background, antes de AX e das checagens de janela) e recusa com `no_input_permission`, sem mandar nada;
- o cérebro para a tarefa com "Task stopped: macOS is blocking Freefall's clicks and keys. Turn on Freefall in System Settings > Privacy & Security > Accessibility (if it already looks on, remove it with − and add it again), then ask again"; comandos instantâneos e o Insert mostram a mesma frase;
- `no_input_permission` entrou na lista de erros do protocolo, e o README explica o caso.

**Revisão independente:** "ship" com ajustes. Ajustes feitos: a frase cobre a chave que parece ligada mas é de um build antigo; teste de que o app de verdade usa a checagem real; teste de que a permissão é dita antes de app ausente ou janela coberta; mensagens do comando instantâneo e do Insert. Ficou de fora: um comando por elemento (`press #N`) feito com a tabela de antes da perda da permissão volta como `stale_target`, e a tarefa para na linha seguinte.

## Rodada 4: resultado (17/12, madrugada)

**Motivo:** no teste do Felipe (16/12, 21:18), o Freefall não desenhou nada no Excalidraw e disse que tinha desenhado. O histórico mostrou quatro causas:
1. o whisper ouviu "Nature draw in Scarlet draw" em vez de "Now draw in Excalidraw";
2. o Brave estava atrás da janela do Claude, e o modelo chutou onde ficava a barra de ferramentas;
3. no Background sem app fixo, cada clique vai para a janela que está por cima, então os cliques e arrastos provavelmente caíram no Claude;
4. o modelo mandou ações e "pronto" na mesma resposta, sem olhar o resultado.

**Entrou no `felipe/dev`** (suíte Python completa: 3908 passando, 35 pulados, nenhuma falha; Swift Core 277, Client 222, App 49, todos passando; ruff limpo):

- **Olhar antes do "pronto"** (`fix/verify-before-done`): quando a mesma resposta tem ações de mouse ou teclado e `done`, o `done` fica segurado e o modelo ganha um turno a mais com a tela nova (uma vez por tarefa, sem loop). "A tela não mudou nada" só é dito com prova (um quadro depois da última ação, com os mesmos bytes). No Background, se o app pode estar escondido, o modelo é instruído a não repetir nada e avisar o usuário; com arrastos, lembra que alguns canvas ignoram arrastos em segundo plano. Em tarefas de mensagem que já digitaram ou enviaram, não há turno a mais (evita mensagem duplicada). Desligado em dry-run, Guide, último turno e planejadores de teste.
- **Janela coberta no Background** (`fix/background-hidden-target`): antes de clicar, arrastar ou rolar, o app confere a lista de janelas. Se a janela do app em que ele está trabalhando estiver coberta por outro app naquele ponto, a linha é recusada antes de qualquer ação, e o modelo recebe `off_target_point` com o nome do app da frente e o que fazer (`open "Nome"` ou pedir ao usuário para trazer o app). Exceções: painéis do sistema (Salvar/Abrir), app para o qual o usuário trocou, e o modo Privado (cliques em partes cobertas continuam indo para o app alvo; outros apps nunca são nomeados).
- **Dicas do Excalidraw** (`fix/drawing-tips-and-voice-vocab`): atalhos das ferramentas, como desenhar, rotular e ligar formas, fluxograma com cmd+seta e importação de Mermaid, conferidos no código do Excalidraw (0d0121807d4b). Aparecem só quando o app da frente é o Excalidraw, ou quando um navegador está na frente e o pedido ou um `open` cita o Excalidraw. Guide recebe só os fatos; dry-run não recebe "olhe antes do done". Ficam separadas das notas do usuário.
- **Nomes de apps para o whisper local:** o pedido de transcrição leva o campo `prompt` com os nomes do app alvo, do app da frente, dos apps com dicas e dos apps com notas (até 200 caracteres). Só vai para transcrição que fica no Mac (whisper-local ou servidor em loopback); a transcrição na nuvem continua igual. Uma transcrição que só repete dois ou mais desses nomes é descartada como eco.
- **Modelo de voz:** o whisper-server do Felipe passou do `ggml-small` para o `ggml-large-v3-turbo-q5_0` (574 MB, SHA-256 conferido), com cerca de 660 MB de memória. A cópia do LaunchAgent antigo está em `freefall-whisper/com.felipeteodoro.freefall-whisper.plist.small-backup`. Teste com voz sintética: "Now draw in Excalidraw" só saiu certo com o `prompt` de nomes.

**Não testado ao vivo:** nenhuma das quatro mudanças rodou no Excalidraw de verdade (regra: não pilotar a tela). Falta o Felipe testar.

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

**App instalado:** `~/Applications/Freefall.app` é o build do `felipe/dev` aef0b0a (17/12, 23:43: olha a tela depois de abrir um link antes de dizer "pronto"; o anterior, 948726e, versão 0.3.0 oficial com as melhorias do fork, está em `backup/Freefall-v0.3.0-948726e.zip`, o f030c5c em `backup/Freefall-f030c5c.zip`, o da rodada 4, a738f6c, em `backup/Freefall-r4-a738f6c.zip`, e o da rodada 3, 41c4d7e, em `backup/Freefall-r3-41c4d7e.zip`), com a assinatura local estável "Freefall Local Signing" (`app/scripts/local-identity.sh`). Os próximos builds assinados com ela mantêm as permissões do macOS. Na troca da assinatura ad-hoc para a estável, as permissões antigas deixam de valer (o `tccd` registra "Failed to match existing code requirement"): é preciso remover o Freefall de Gravação de Tela, Acessibilidade, Monitoramento de Entrada e Microfone e liberar de novo. O original está em `backup/Freefall-0.2.0-original.zip`. Na primeira abertura do aef0b0a o macOS pediu de novo para o Freefall ler a chave do Gemini no Keychain ("Permitir Sempre"); enquanto o aviso fica sem resposta, o cérebro não sobe.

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

## Próximos passos (atualizado 17/12, noite)

1. Teste da rodada 4 no Mac, agora com a Acessibilidade ligada (antes de testar entrada, conferir no `TCC.db` que `kTCCServiceAccessibility` do `ai.freefall.app` está em 2): no Excalidraw (Drive e Background, com o Brave atrás de outra janela), pedir um fluxo de três caixas; conferir se o Freefall olha a tela antes do "pronto", se recusa o clique em janela coberta e se a voz entende "Excalidraw".
2. Depois:
   - Adobe Illustrator: dicas não entraram (a documentação da Adobe não abriu para conferir os atalhos);
   - feito na 0.3.0: o cliente macOS manda campos de busca como `AXSearchField`; falta a tabela de elementos dizer se o campo está dentro de uma página (hoje uma busca de página escolhida pela tabela não pergunta antes do Return);
   - portar os PRs #740, #782 e #494 para o leitor de comandos em Rust e regenerar `clients/brain/lines/tests/fixtures/lines_cases.json`;
   - Windows e Rust: caixas de várias linhas aparecem como "field" e o Return ainda passa pela nota do avaliador; o Background do Windows ainda para a tarefa em vez de recuperar;
   - itens "talvez" da triagem: #392 (manter o `brain.log`), #353, #417, #479.
