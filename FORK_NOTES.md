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

## Próximos passos

- Rodada 2: triar os 299 PRs restantes.
- Corrigir no fork: problemas 2, 3, 5, 6 e 7.
- Gerar um build do app numa pasta separada para o Felipe testar (sem substituir o app instalado).
