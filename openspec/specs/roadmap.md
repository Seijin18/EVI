# EVI roadmap

**Reestruturado em 2026-10-10** após revisão de produto pelo fluxo de uso
([`docs/ux-review-2026-10.md`](../../docs/ux-review-2026-10.md)). A revisão de
2026-08-12 priorizou a base (hardening, correção, testes) e essa fase está
fechada. A fila agora é guiada pelo que o usuário percebe no dia a dia.

Histórico das etapas 1–17: [`BACKLOG.md`](../BACKLOG.md). Requisitos já
implementados vivem nas specs desta pasta; este arquivo descreve só o que **falta**.

---

## Princípio

> O EVI deve chegar até a pessoa no momento certo com o que exige ação, em vez de
> esperar ser perguntado.

Evidência que motivou a virada (Postgres, 2026-10-10): uso do `/chat` caiu de
520 mensagens (jun) para 0 (set/out); 37 compromissos extraídos do WhatsApp,
**0 confirmados**; stack parada ~6 semanas sem ninguém notar; "O que você pode
fazer?" entre os pedidos mais repetidos.

Canal de saída proativa: **Telegram**. O WhatsApp (Evolution/Baileys, número
pessoal, não-oficial) fica como fonte de leitura e canal de controle de baixo
volume — a Business API oficial proíbe chatbots de uso geral desde 15/01/2026 e o
caminho não-oficial tem risco de banimento por heurística. O EVI não envia
mensagens a terceiros por conta própria.

---

## Concluído (base) — Etapas 12–14, 17

| Etapa | Change | Entrega |
|---|---|---|
| 12 | `evi-runtime-hardening` | Isolamento de sessão, auth em todas as rotas mutáveis, serviços de dados em `127.0.0.1`, fuso via `now_local()`, deps pinadas, `soft_fail` |
| 13.1 | `evi-remove-dev-bridge` | Dev bridge removido (nunca rodou no container) |
| 13.2 | `evi-tool-result-contract` | `ToolResult` + `parse_windmill_result`; corrigiu falso "scheduled" |
| 13.3–13.5 | `evi-small-correctness` | Retry/motivo nos envios, heartbeat, eviction de `seen_ids` |
| 14.1 | `evi-container-smoke-ci` + `evi-smoke-isolation-fix` | Smoke de container na CI com isolamento de volumes/env |
| 14.2–14.7 | `evi-test-coverage-core` | +62 testes no caminho de tráfego (poller, Evolution, db com PG real, webhook) |
| 17 | `evi-contact-vcard-import` | Nomes da agenda por `.vcf` |

---

## Fila — em ordem de dependência

Um change ativo por vez. Cada item abaixo vira `openspec/changes/<slug>/` quando
o anterior for arquivado.

### Etapa V1 — Simulação do sistema montado — **Done** (2026-10-10)

Change: [`evi-sim-harness`](../changes/archive/2026-10-10-evi-sim-harness/proposal.md).
As-built: 21 cenários (real-usage 11, whatsapp 3, failure 3, adversarial 3, smoke 1); `critical` 3/3 live e verdes em replay (job `sim-replay` na CI). Achou e corrigiu: timeout ausente no cliente Gemini, fake Windmill aceitando chaves extras, docstring de `set_whatsapp_contact_name`.

**Por quê.** Os testes atuais mockam o LLM e as integrações; os problemas que
chegaram ao uso real estavam no sistema montado (tool errada, data relativa
errada, envelope do Windmill, path no container). E os harnesses "live" rodam
contra as contas reais e poluem a produção (3 compromissos "Teste digest Telegram").

**Escopo.** Projeto compose `evi-sim` isolado, com a imagem de produção, o poller
real do Telegram, o webhook real do Evolution, LLM real e os scripts Windmill reais;
falsos só nas bordas (Google, Telegram API, Evolution API) e no relógio
(libfaketime). Cenários YAML com expectativas sobre estado e efeitos; corpus inicial
derivado do uso real, de falhas e de injeção; taxa de aprovação com repetição;
record/replay do LLM para a CI.

**Pronto quando:** cenários `critical` 3/3 com LLM real e verdes em replay na CI.

### Etapa V2 — Validação com base no uso real — `evi-usage-validation` — **Done** (2026-10-10)

Change: [`evi-usage-validation`](../changes/archive/2026-10-10-evi-usage-validation/proposal.md).
As-built: `turn_log` em todo turno, `/bom` `/ruim`, sinais implícitos diários, relatório semanal (segunda 00:30), sonda diária somente-leitura, `evi-sim promote`, captura de formatos do Evolution. Ativação em produção depende dos schedules no Windmill.

**Por quê.** Nada mede se o EVI funciona para o usuário depois de integrado; os
sinais da revisão de 2026-10-10 só apareceram por consulta manual ao Postgres.

**Escopo.** `turn_log` com resultado estruturado das tools; sinais explícitos
(`/bom`, `/ruim`) e implícitos (correção, reformulação, falha); relatório semanal
com KPIs contra linha de base; sonda diária somente-leitura em produção; dados de
teste fora dos KPIs; `evi-sim promote` transforma falha real em cenário
anonimizado. Regra nova: todo change de comportamento declara "Validação em uso
real" (KPI, limiar, janela).

**Dependência.** V1 (o `promote` escreve cenários do simulador).
**Pronto quando:** 2 relatórios semanais seguidos entregues; 1 falha real promovida.

### Etapa 18 — Briefing matinal + guarda de injeção mínima — **Done** (2026-10-10)

Change: [`evi-morning-briefing`](../changes/archive/2026-10-10-evi-morning-briefing/proposal.md).
As-built: briefing determinístico com claim atômico por dia, histórico persistido, snapshot fixado; `wrap_external` em briefing, perfis, resumo e extração WhatsApp. Ligar com `EVI_BRIEFING_ENABLED=true` + schedule no Windmill.
Recuado para depois de V1/V2: nasce com cenários de simulação (`SIM-BRIEF-*`) e
com linha de base de uso para medir o efeito.
Briefing determinístico no Telegram (agenda, tarefas, e-mails que pedem ação,
pendências WhatsApp), numerado, com falha parcial visível; responder ao briefing
age sobre os itens. Inclui a parte mínima do #37: conteúdo de terceiros delimitado
(`wrap_external`) nos quatro caminhos que chegam ao grafo principal.

**Pronto quando:** briefing chega todo dia por 2 semanas; `evi_briefing_replied_total`
> 0 em pelo menos metade dos dias.

### Etapa 19 — Lembretes que disparam — `evi-reminders` — **Done** (2026-10-10)

Change: [`evi-reminders`](../changes/archive/2026-10-10-evi-reminders/proposal.md).
As-built: loop in-process com claim atômico, recorrência por preset com `anchor_day`, adiar/feito sem mover a série, atrasado nunca descartado. Ligar com `EVI_REMINDERS_ENABLED=true`.

**Por quê.** "Me lembra às 18h de pagar o boleto" é o recurso mais básico de
qualquer assistente por mensagem (Zapia, Perplexity, Poke) e hoje é impossível: o
EVI só cria evento no Google Calendar e depende da notificação de outro app.

**Escopo.**
- Tabela `reminders` (`id, due_at timestamptz, text, rrule NULL, status, chat_id,
  created_from`), tools `create_reminder`, `list_reminders`, `cancel_reminder`
  registradas no `registry.py`.
- Disparo por **loop in-process** no `agent-api` (mesmo padrão do
  `telegram_poller`, tick de 30 s), não por cron do Windmill: pontualidade é o
  que define confiança (crítica recorrente ao Poke são lembretes atrasados), e um
  cron por minuto no Windmill é mais pesado e mais uma dependência no caminho.
- Recorrência via `dateutil.rrule` (diária, semanal, mensal, dias úteis).
- Resposta ao lembrete: "feito", "adia 1h", "adia para amanhã" (snapshot como no
  briefing).
- Lembrete atrasado (stack fora do ar) é entregue ao voltar com a marca
  "atrasado", nunca descartado em silêncio.

**Fora.** Escalonamento para SMS/ligação; lembretes para terceiros; envio por WhatsApp.

**Dependência.** Etapa 18 (padrão de entrega + snapshot + `wrap_external`).
**Pronto quando:** desvio de disparo < 60 s em 95% dos casos (medido no log).

### Etapa 20 — Pendências de resposta e promessas — `evi-reply-debts` — **Done** (2026-10-10)

Change: [`evi-reply-debts`](../changes/archive/2026-10-10-evi-reply-debts/proposal.md).
As-built: estado por conversa direta, pendências determinísticas, promessas por padrão, combinados só com data, briefing em 3 grupos, fim da notificação avulsa. Ligar com `EVI_REPLY_DEBTS_ENABLED=true`.

**Por quê.** A extração de "compromissos" teve 0 confirmações em 37 itens. Os
itens chegam sem data ("Jantar"), sem sentido ("baixeii pra te mandar") ou sem
contexto para decidir. Repensar o alvo, não ajustar limiar. Referência:
Superhuman Auto Reminders (mensagens enviadas sem resposta).

**Escopo.**
- (a) **Esperando sua resposta**: conversa direta cuja última mensagem é do
  contato e tem mais de `N` horas. Determinístico, sem LLM.
- (b) **Promessas suas**: mensagens enviadas por você com padrão de compromisso
  ("te mando amanhã", "vejo e te falo"). Exige ingerir mensagens `fromMe` —
  **verificar** se o webhook/`evolution_filter` hoje as descarta (há echo guard).
- (c) Combinados com data explícita — a extração atual, restrita a itens com data
  resolvida.
- Cada item com trecho da conversa (`wrap_external`), data resolvida e ação de
  um toque. Entram no briefing; notificação avulsa deixa de existir.
- Métrica: taxa de confirmação por tipo.

**Decisão embutida.** Se a taxa de confirmação de (b)+(c) ficar abaixo de 30%
após duas semanas, desligar a extração por LLM e manter só (a).

**Dependência.** Etapa 18.

### Etapa 21 — Mensagens de voz — `evi-voice-input` — **Done** (2026-10-10)

Change: [`evi-voice-input`](../changes/archive/2026-10-10-evi-voice-input/proposal.md).
As-built: voz no Telegram e no chat de controle transcrita pelo Gemini com eco; áudio de terceiros nunca baixado. Ligar com `EVI_VOICE_ENABLED=true`.

**Por quê.** No Brasil, áudio é o modo padrão no WhatsApp; Zapia e Luzia nasceram
transcrevendo áudio. Hoje o EVI ignora `audioMessage`/voice.

**Escopo.**
- Voz no Telegram (`getFile`, OGG/Opus) e no chat de controle do WhatsApp
  (`audioMessage` via Evolution) → transcrição pelo Gemini (entrada de áudio
  nativa) → mesmo fluxo do texto, com a transcrição ecoada na resposta.
- Só áudio do próprio usuário. Áudios de terceiros não são transcritos por padrão.
- Com `EVI_LLM_PROVIDER=ollama`: resposta "áudio não suportado neste modo".

**Nota.** Reabre parcialmente o item cortado "Llava + Whisper": o motivo do corte
era rodar localmente na GTX 1060 3 GB. Via Gemini não usa GPU e cabe no free tier.
Ressalva: no free tier o Google pode usar o conteúdo para treino — aceitável para
comandos ditados ao próprio assistente, por isso o limite a áudio do usuário.

### Etapa 22 — Confiabilidade percebida — `evi-perceived-reliability` — **Done** (2026-10-10)

Change: [`evi-perceived-reliability`](../changes/archive/2026-10-10-evi-perceived-reliability/proposal.md).
As-built: watchdog externo (timer de usuário), `/ajuda` sem LLM, ack de tool lenta (`EVI_SLOW_ACK_SEC`), aviso de OAuth no turno com o controle diário da sonda.

Itens pequenos, independentes, que mudam a confiança no dia a dia.

| Item | Escopo |
|---|---|
| Alerta "EVI fora do ar" | `scripts/evi-watchdog` (systemd timer no host, fora do compose) chama `/health`; após 2 falhas seguidas manda direto na API do Telegram. Não pode depender do próprio EVI |
| "O que você pode fazer?" | Resposta curta e estável com 6–8 exemplos reais (`/ajuda` em `chat_commands` + linha no `AGENTS.md`) |
| Ack imediato | Tool que passa de ~5 s manda "fazendo…" antes do resultado (núcleo do antigo #38) |
| OAuth expirado | Detectar `reason=oauth` e avisar uma vez por dia com o link de reconexão do Windmill |

### Etapa 23 — Modelo de ameaça de injeção (restante) — `evi-prompt-injection-model` — **Done** (2026-10-11)

Change: [`evi-prompt-injection-model`](../changes/archive/2026-10-11-evi-prompt-injection-model/proposal.md).
As-built: Telegram restrito ao chat do usuário, exclusão de e-mail com prévia do código e "sim" na mensagem seguinte, guarda de escrita por origem do turno, saídas de tools delimitadas, `evi-test injection`.

A parte mínima (delimitação) entra na Etapa 18. Fica aqui:
- Confirmação obrigatória antes de tool destrutiva (`delete_emails_by_query` com
  mais de N itens, ou qualquer exclusão) — fluxo de dois passos.
- Allowlist de tools por origem do turno (turno disparado por conteúdo externo
  não tem tools de escrita).
- Corpus adversarial em `tests/fixtures/injection/` + `evi-test injection`.
- Referência: material de hardening do OpenClaw (conteúdo externo é hostil por
  padrão; nunca expor config/segredos).

### Etapa 24 — Execução em background (restante) — `evi-background-execution`

Depois do ack imediato (Etapa 22): tarefas longas desacopladas do turno, com
cancelamento e resultado entregue depois. Só abrir se o ack não bastar na prática.

### Etapa 25 — Promessas com contexto — `evi-promise-context` — **Done** (2026-10-13)

Change: [`evi-promise-context`](../changes/archive/2026-10-13-evi-promise-context/proposal.md).
As-built: padrão = gatilho, LLM (OpenRouter ZDR, `google/gemma-4-31b-it`) = juiz com a conversa antes/depois; `llm_structured.run_structured` (provedor por tarefa, ZDR fixo, teto diário); fila `needs_eval` nas colunas de `pending_commitments` avaliada pelo loop in-process (atraso 30 min, retry 30 min, 48 h → `pending`); varredura diária de cumprimento; `promise-reeval`; avaliador `llm-eval promise` (93% sintético); canais fora das dívidas; dedupe da Evolution.

### Etapa 26 — Conhecimento de contato — `evi-contact-knowledge` — **Done** (2026-10-13)

Change: [`evi-contact-knowledge`](../changes/archive/2026-10-13-evi-contact-knowledge/proposal.md).
As-built: `profile.md` com `## Fatos`/`## Em aberto` (substituídos, com data de evidência) e `## Notas` (só do usuário); `update_contact_knowledge` incremental via `run_structured("CONTACT_KNOWLEDGE")` (Gemma 4 26B → Qwen 3.8, OpenRouter ZDR) com janela de mensagens, validação de datas e filtro de injeção; timeline com os dois lados; `canonical_jid` (`wa_jid_alias`); lote diário 03:30 por JID (até 15); `contact-knowledge-migrate` e `contact-identity-migrate` (dry-run por padrão).

### Etapa 27 — Revisão de segurança — `evi-security-review` — **Done** (2026-10-13)

Change: [`evi-security-review`](../changes/archive/2026-10-13-evi-security-review/proposal.md).
As-built: modelo de ameaças e registro de 28 achados (`docs/security/`); `agent-api`/Windmill só em `127.0.0.1`; webhook global da Evolution desligado; segredos rotacionados por `evi-rotate-secrets`; autenticação obrigatória por padrão (`/metrics` incluído); grupo de controle do WhatsApp só aceita `from_me`; CVEs corrigidos; job `security` na CI (`evi-security-scan --ci`). Abertos para o usuário: Ollama (F5), plano Gemini (F6), SSH/ufw, WhatBot, OAuth, login do Windmill.

### Etapa 28 — Nomes de contato — `evi-contact-names` — **Done** (2026-10-13)

Change: [`evi-contact-names`](../changes/archive/2026-10-13-evi-contact-names/proposal.md).
As-built: script Windmill `list_contacts` (People API, só nome+telefones); `name_source` (`user`/`agenda`/`vcard`) e `apply_entries` genérico (nome do usuário nunca sobrescrito, ambíguos e números estrangeiros ignorados); `/jobs/contact-names-sync` (dry-run por padrão) e wrapper Windmill com schedule 03:15 desligado até o OAuth `gcontacts`; `@lid` herda nome do telefone; pergunta semanal no briefing de segunda com respostas determinísticas "nomeia N <nome>"/"ignora N" e sugestão de nome com evidência literal (`CONTACT_NAME_HINT`).

### Etapa 29 — Revisão de usabilidade — `evi-ux-review` — **Done** (2026-10-13)

Change: [`evi-ux-review`](../changes/archive/2026-10-13-evi-ux-review/proposal.md).
As-built: revisão em `docs/ux/review-2026-10.md`; briefing com `text_user` (HTML do Telegram, pessoa em negrito, uma linha por item, `+N` com frase, rodapé de comandos, ≤ 25 linhas com seções colapsadas) e `text_model` (marcado) na sessão; guarda que remove marcadores «externo» de qualquer texto ao Telegram; listas diretas e acks limpos (`ux_format`); aviso de OAuth legível; fechamentos v2 nas dívidas de resposta.

---

### Revisão de 18/10 — próxima fila

Origem: [`docs/product-review-2026-10-18.md`](../../docs/product-review-2026-10-18.md) — uma
semana de uso real comparada às referências (Google CC, Pulse, Poke, Superhuman, Zapia,
Perplexity, OpenClaw). Em ordem; cada etapa é um change.

### Etapa 30 — Alertas de indisponibilidade das fontes — `evi-source-health-alerts` — **Done** (2026-10-18)

Change: [`evi-source-health-alerts`](../changes/archive/2026-10-18-evi-source-health-alerts/proposal.md).
As-built: `connectionState` da Evolution no watchdog (aviso após 2 min, um por queda + reconexão), no `/health` (degraded) e na sonda (`disconnected`); tabela `source_status`; selo de fontes fora no topo do briefing (Google agrupado); aviso de OAuth explica o modo Teste de 7 dias; `EVI_SOURCE_ALERTS_ENABLED` (padrão ligado).

O WhatsApp ficou desconectado 14–18/10 e o OAuth do Google expirou em 18/10 sem o usuário
saber pelo EVI (Poke: confiança = precisão + pontualidade).

| Item | Escopo |
|---|---|
| Sonda do WhatsApp | `connectionState` da Evolution como check da sonda diária e do watchdog (a cada execução do timer); aviso no Telegram em ≤ 10 min, uma vez por queda, com o que fazer (gerar QR) e aviso de volta |
| Selo no briefing | Fonte fora (WhatsApp, Google por OAuth, Telegram) vira uma linha no **topo** do briefing com desde quando e a ação, em vez de seção vazia ou erro no meio |
| OAuth recorrente | Texto do aviso explica o ciclo de 7 dias do modo "Teste" e a saída definitiva (publicar o app em Produção) |

### Etapa 31 — Briefing com um toque — `evi-briefing-buttons` — **Done** (2026-10-18)

Change: [`evi-briefing-buttons`](../changes/archive/2026-10-18-evi-briefing-buttons/proposal.md).
As-built: botões inline por item acionável (✅/✖) e 👍/👎 no briefing; `callback_data` `b1:<dia>:<m|e>:<n>:<ação>` resolvido pelo snapshot do dia e tipo com `message_id` conferido (falha fechada); mesmas ações determinísticas das respostas por número; `briefing_log.feedback`; webhook aceita `callback_query`.

2/8 briefings respondidos: responder exige digitar "confirma N" (Google CC: agir com um toque).

| Item | Escopo |
|---|---|
| Botões inline | Itens acionáveis do briefing ganham botões do Telegram (✅ feito/respondido · ✖ dispensar; 🗓 agendar para combinados) que chamam o mesmo código determinístico das respostas por número |
| 👍/👎 | Botões no rodapé gravam o feedback do briefing (`turn_log.feedback` ou `briefing_log`) |
| Segurança | `callback_query` só do chat do usuário; dados do botão assinados/curtos, nunca texto de terceiros; idempotente |

### Etapa 32 — Resumo de WhatsApp rápido — `evi-whatsapp-summary-cache` — **Done** (2026-10-18)

Change: [`evi-whatsapp-summary-cache`](../changes/archive/2026-10-18-evi-whatsapp-summary-cache/proposal.md).
As-built: `message_timeline.recent_rows` (timeline local, dois lados, leitura do fim do arquivo); Evolution só para grupos da whitelist ou período sem dados locais, em paralelo com orçamento de 8 s; cache do resumo 10 min por (dias, mensagem mais nova).

> Decisão (18/10): em vez de pré-computar no lote noturno, ler a timeline local (já alimentada pelo webhook, dois lados) e ir à Evolution só para grupos e lacunas, em paralelo.

`list_recent_whatsapp_messages`/`summarize_whatsapp_messages` levam ~46 s e puxam o p95 para 51 s.

| Item | Escopo |
|---|---|
| Cache | Resumo por conversa pré-computado no lote noturno e atualizado de forma incremental; a tool responde do cache e só complementa o que chegou depois |
| Meta | p95 das tools de WhatsApp < 5 s; p95 geral < 15 s |

### Etapa 33 — Descoberta e prévia da noite — `evi-discovery-tips` — **Done** (2026-10-18)

Change: [`evi-discovery-tips`](../changes/archive/2026-10-18-evi-discovery-tips/proposal.md).
As-built: dica rotativa no rodapé do briefing da manhã (capacidade não usada em 14 dias, primeira linha a sair no teto); prévia da noite às 21h publicada; botão 🔔 / "lembra N" cria lembrete amanhã 9h.

Lembretes e voz: 0 usos na primeira semana (Zapia: são o mínimo esperado; aqui ninguém soube).

| Item | Escopo |
|---|---|
| Dica rotativa | Uma linha no rodapé do briefing com uma capacidade pouco usada (lembrete, áudio, "o que você sabe sobre X"), escolhida pelo que ainda não foi usado |
| Prévia da noite | Schedule `kind=evening` às 21h (Pulse/CC) com "quer um lembrete?" para itens com prazo amanhã |

### Etapa 34 — Esperando resposta deles — `evi-awaiting-their-reply` — **Done** (2026-10-18)

Change: [`evi-awaiting-their-reply`](../changes/archive/2026-10-18-evi-awaiting-their-reply/proposal.md).
As-built: seção de segunda "⏳ Esperando resposta deles" (você falou por último há 3–30 dias com pergunta/pedido), ✖ ignora aquela mensagem, 🔔 lembra amanhã 9h; nada é enviado ao contato.

Superhuman Auto Reminders: lembrar de cobrar quem não respondeu **você**.

| Item | Escopo |
|---|---|
| Detecção | Conversa direta em que o usuário foi o último a falar há > N dias e a mensagem dele tem pergunta/pedido (determinístico, sem LLM) |
| Entrega | Seção semanal do briefing de segunda, até 3 itens, com "cobrar"/"ignorar" |

### Etapa 35 — Tarefas agendadas — `evi-scheduled-tasks` — **Done** (2026-10-18)

Change: [`evi-scheduled-tasks`](../changes/archive/2026-10-19-evi-scheduled-tasks/proposal.md).
As-built: tarefas agendadas por conversa (presets dos lembretes; ≤ 10 ativas, ≤ 6 execuções/dia); execução em turno `scheduled` só com tools de leitura sem efeito colateral, guarda recusa escrita nesse canal; criação só por pedido do próprio usuário (encaminhada não cria); resposta no Telegram com o título.

Perplexity: "toda sexta 18h, resuma meus e-mails da semana".

| Item | Escopo |
|---|---|
| Agendamento | Pedido em linguagem natural vira tarefa recorrente (mesmos presets dos lembretes) que roda uma pergunta no horário |
| Execução | Turno sem usuário, só tools de leitura (allowlist por origem), resultado no Telegram; teto de execuções/dia |

### Etapa 36 — Precisão da extração — `evi-extraction-precision` — **Done** (2026-10-20)

Change: [`evi-extraction-precision`](../changes/archive/2026-10-20-evi-extraction-precision/proposal.md).
As-built: dívida de resposta ignora acenos ("Boa" logo após fala do usuário, vocabulário v3) e só consulta o juiz LLM (`DEBT`, OpenRouter ZDR) em mensagens ambíguas, com veredito guardado por mensagem e falha segura (sem veredito = continua dívida); o item mostra a última fala do usuário. Tarefas por regex **sem data** passam pelo juiz `TASK` (`needs_eval`, ≤ 6 tentativas, fallback 48 h). Reações 👍/👎 (`message_reaction`) em mensagem do briefing ou de resposta do chat viram feedback. `llm-eval debt` 100 % (28), `llm-eval task` 97–100 % (32).

### Etapa 45 — Gerir a grade de estudos — `evi-study-manage` — Proposto (#79, [`queued/`](../queued/evi-study-manage/proposal.md))

Executar **antes** do `evi-approval-inbox` (#68), que migra as confirmações `s1:`. Comandos determinísticos só do dono, sem LLM: `/grade` (publicados/rascunhos/removidos por disciplina), `/grade <disciplina>` (lista paginada), `/grade publicar` (rascunhos órfãos), `/grade apagar <disciplina> [dd/mm]` e `/grade sem aula <disciplina> <dd/mm>` (pergunta 🗑 Apagar da agenda / ↩ Manter, só `event_id` próprio, ≤ 40 por toque, marcador `sem_aula` manual respeitado no reimport), `/grade descartar rascunhos` (só local).

### Etapa 44 — Calendário de estudos — `evi-study-calendar` — **Done** (2026-11-07)

Change: [`evi-study-calendar`](../changes/archive/2026-11-07-evi-study-calendar/proposal.md).
As-built: grade em CSV (`;` ou `,`, datas `DD/MM/AAAA` ou ISO) enviada no Telegram, validada por linha e publicada na agenda secundária "Estudos" (informada por `EVI_STUDY_CALENDAR_ID`, pois o escopo OAuth não lista agendas) só após confirmação `s1:`; reimportar é idempotente, remover só pergunta e mudança de horário vira `update_event`; scripts Windmill `update_event`/`delete_event`; material por documento ou foto associado à aula (dedupe por hash, `watched_folders/estudos/`), texto de PDF/DOCX/PPTX extraído em subprocesso limitado e indexado no RAG com disciplina e data (`sem_indice` se o embedding falhar); seção "📚 Estudos" no briefing, lembretes de prova/entrega (7 d e 1 d) e `/estudos`; `estudos.tar.gpg` no backup. Sem LLM e sem container novo. Pendências do usuário: criar a agenda, definir o ID, implantar os scripts. Fica para `evi-study-summaries`: resumos e perguntas.

### Etapa 43 — Validação das respostas — `evi-answer-validation` — **Done** (2026-11-07)

Change: [`evi-answer-validation`](../changes/archive/2026-11-07-evi-answer-validation/proposal.md).
As-built: `answer_validation` (impressão digital das saídas das tools só em memória; `action_without_tool` quando nenhuma escrita deu certo — escrita recusada ou só enfileirada não conta —, `unsourced_date`/`unsourced_number`; só o tipo vai para `turn_log.validation`); modo `EVI_ANSWER_VALIDATION=shadow` (padrão), `rewrite` desligado (só reescreve verbo em 1ª pessoa quando nenhuma escrita deu certo, com a prévia de exclusão sempre anexada); juiz amostral `answer_judge` de outra família, **opt-in** (`EVI_ANSWER_JUDGE_RATE`, provedor forçado a OpenRouter com zdr/deny, só abaixo de 50 % do teto diário, em thread fora do caminho da resposta, trechos truncados e com segredos redigidos, só notas inteiras em `turn_log.judge`); Wilson 95 % e `--min-lower-bound` em debt/task/promise; `llm-eval label-sheet`/`kappa`; `llm-eval answer` (26 casos, 26/26, IC95 87–100 %); seção "Validação das respostas" no relatório semanal. Pendências do usuário: ligar o juiz; auditar o shadow por ≥ 14 dias antes de considerar o `rewrite`.

### Etapa 42 — Backup e restauração — `evi-backup-restore` — **Done** (2026-11-07)

Change: [`evi-backup-restore`](../changes/archive/2026-11-07-evi-backup-restore/proposal.md).
As-built: `scripts/evi-backup` (Python stdlib): `pg_dump`/`pg_dumpall` e `tar` (dentro do `agent-api`, onde o root lê tudo; ilegível = falha) em pipeline para `gpg` sem texto puro em disco; manifesto com SHA-256, tamanhos, `tar_entries` e contagens antes/depois; `.partial` → rename; retenção 7 diários + 4 semanais; segundo destino por `rsync` para `.partial`; flock, timeouts, estado em `~/.local/state/evi/backup.json`. `--verify` confere integridade sem chave privada; `--verify-key <arquivo>` (informada na hora, GNUPGHOME temporário) restaura num container descartável sem rede e compara contagens no intervalo [mín, máx]. Timers de usuário (03:30 e domingo 05:30). Watchdog alerta uma vez acima de 36 h ou verify falho; `make status` mostra a idade. Execução real com chave efêmera: 25,4 MB em 8,9 s; restauração completa em 9,2 s com 512 MB. F13 fechado (F45–F48 novos). Ativar: criar a chave GPG, guardar a privada fora da máquina, definir `EVI_BACKUP_GPG_RECIPIENT` e instalar os timers.

### Etapa 41 — Busca na conversa — `evi-conversation-search` — **Done** (2026-11-07)

Change: [`evi-conversation-search`](../changes/archive/2026-11-07-evi-conversation-search/proposal.md).
As-built: módulo puro `conversation_search` (separa quem falou, busca sem acento só no corpo, todas as palavras, contexto ±1, formatação com `wrap_external`, teto de 3000) e a tool `search_whatsapp_conversation` (somente leitura, também em turno agendado): contato resolvido em modo `local_only` (sem Evolution nem escrita), política de leitura checada antes de ler (raw e canônico; política indisponível recusa), grupo recusado, sem histórico oferece o backfill sem executá-lo; métricas por reason na seção "Busca na conversa" do relatório. Origem: "tem algo sobre o Marcelo na conversa com a Lígia?" (29/10). A lista de contatos ambíguos agora manda listar cada contato com o número.

### Etapa 40 — Identidade dos contatos — `evi-contact-identity` — **Done** (2026-11-07)

Change: [`evi-contact-identity`](../changes/archive/2026-11-07-evi-contact-identity/proposal.md).
As-built: `phone_identity.normalize_phone/variants/jid_kind` (sem dependência nova; substitui o código de variantes da política); `whatsapp_contacts` ganha `kind`, `phone_e164` (único por pessoa), `name_norm` (nomes separados por `|`) e `dup_of`; uma só busca em SQL (nome exato primeiro, pessoa antes de grupo, número parcial só pelo final) usada por registro, filesystem e comandos de política, com o caminho antigo como complemento quando o banco não tem o nome exato; dar nome de pessoa a grupo é recusado; `/contatos duplicados` + fusão confirmada por botão (diretório antes do SQL, política mais restritiva vence, JID descartado vira alias que `canonical_jid` segue até 3 saltos); `scripts/evi-contacts audit|apply --yes` (transação única com LOCK e backup por execução). Origem: falha da busca "Lígia" em 29/10. Pendência de operação: rodar `evi-contacts apply --yes` após o deploy.

### Etapa 39 — Política de contatos — `evi-contact-policy` — **Done** (2026-11-07)

Change: [`evi-contact-policy`](../changes/archive/2026-11-07-evi-contact-policy/proposal.md).
As-built: tabela `contact_policy` (ausência de linha = padrão: contato lê e recebe, grupo não); portão de ingestão logo após o parse do webhook (drop `reason: policy` sem texto); guarda de envio em `send_whatsapp_text` e no provider; comandos determinísticos no Telegram com confirmação `p1:` (uso único, chat e usuário permitidos, nomes sanitizados); "para de ler" vale também para leituras de histórico, backfill e replay do log; apagar o que já foi guardado só com segunda confirmação, enquanto o bloqueio vale, e `purged_at` impede que o log do webhook refaça o apagado; falha de banco usa a última política conhecida e senão fecha. `setup-evolution.sh` passa a `groupsIgnore=false` (aplicar no host é pendência). Limites do purge declarados no design. Segurança: F36–F41; bump de `langgraph-sdk`/`pyasn1`.

### Etapa 38 — Custo de LLM nos testes — `evi-test-llm-budget` — **Done** (2026-10-20)

Change: [`evi-test-llm-budget`](../changes/archive/2026-10-21-evi-test-llm-budget/proposal.md).
As-built: `--llm fill` serve do cassete as requisições já gravadas e chama o LLM real só nas novas (append-only, snapshot por run para o `--repeat`); relatório `real N · served M`; cache do `llm-eval` em `data/eval/cache.jsonl`. Gate `critical --repeat 3` sem mudança de prompt: 0 chamadas reais (antes ~100 chamadas / ~580 mil tokens em `live`).

## Futuro — do artigo KDMiLe 2025

Fonte: Araújo & Vega-Oliveros, "Beyond Retrieval: Bidirectional Neuro-Symbolic Validation for Reliable
Graph-RAG" (KDMiLe 2025). Revisão de 27/10/2026. O que a base já tem de equivalente: regra determinística
primeiro e LLM só no ambíguo (dívidas, tarefas), falha segura, fatos estruturados no prompt, atalhos
por regex (`telegram_list`, `direct_task`, revisão de compromissos), avaliações com limiar. O que
entra agora está em `queued/evi-answer-validation` (#65). Abaixo, o que ficou **de fora de propósito** e
quando reabrir.

| Ideia | O que o artigo faz | Como adaptar ao EVI | Reabrir quando |
|---|---|---|---|
| **Atalho sem LLM para consultas compostas** (`evi-direct-answers`, #70) | Classificador de intenção híbrido (regex + embeddings com confiança) manda perguntas composicionais para um ramo simbólico que responde direto do grafo; 3,1× mais rápido (1,56 s vs 4,76 s) e sem alucinação | Roteador para ~5 intenções ("o que tenho hoje", "minhas tarefas", "pendências de resposta", "meus lembretes", "o que combinei com X") que reaproveita os coletores do briefing e renderiza o `text_user`; sem escrita; confiança abaixo do limiar cai no ReAct; resposta marcada como "direta" no `turn_log` | Depois de 14 dias do #69: (1) p95 do chat de agenda/tarefas > 15 s **ou** taxa de `unsourced_*` nesses pedidos > 5 %; (2) conjunto de roteamento rotulado a partir de `turn_log` real com ≥ 98 % de acerto (IC inferior ≥ 0,9) |
| **Rótulo de confiança ("provável")** | Relações inferidas com confiança < 1,0 aparecem como "provável" ao usuário; caminho de gargalo máximo | Itens que o juiz/LLM inferiu (tarefa sem data mantida, promessa avaliada, fato de contato) ganham "(provável)" no briefing; confirmado por ação do usuário sobe para "confirmado" | Se o usuário relatar que não distingue item inferido de certo, ou se a ação em itens inferidos ficar < 30 % |
| **Busca híbrida (BM25 + densa + RRF k=60, MMR)** | Recuperação fundida por RRF; robusta em consultas lexicais e semânticas | `query_university_notes` hoje só faz `similarity_search` (top 3); somar BM25 e fundir por RRF sobre os candidatos do Qdrant | Quando o RAG universitário voltar a ser prioridade, ou se buscas por código/nome exato falharem |
| **Ablação por camada (B1→B4)** | Mede o ganho de cada camada (LLM puro, RAG, grafo, validação) | Para dívidas: regra pura → + aceno → + juiz, sobre histórico real rotulado; mostra se o juiz LLM paga o custo | Junto da primeira rotulagem real do `label-sheet` (#69, tarefa 2.2) |

**Não adotar:** grafo de conhecimento + PyReason/Datalog + regras FOL (o domínio do EVI não é um DAG de
dependências, o Neo4j é opcional e sem uso, e o custo de RAM/dependências não se paga); roteador
multi-agente (o EVI é um ReAct único com tools por desenho); expectativa de ganhos como os 77 pontos
do artigo (baseline fraco com modelos locais de 3–12 B sem conhecimento do domínio; com o Gemini o
ganho é menor). Ressalvas do próprio artigo que valem aqui: n pequeno (zero erro em 57 ≈ até 5 % de erro
real) e concordância moderada entre anotadores (κ ≈ 0,54).

## Deferido (sem data)

| Item | Notas |
|------|-------|
| Snapshots estruturados de sessão (#34b) | Exige `response_format="content_and_artifact"` do LangChain. O briefing (Etapa 18) e os lembretes resolvem os casos de uso concretos com snapshot próprio; reabrir só se "apaga o primeiro" falhar fora deles |
| Briefing semanal / personalização de seções | Depois de medir o diário |
| Botões inline 👍/👎 no Telegram | Exige `callback_query` no poller; a métrica usa resposta textual por ora |
| Pool de conexões Postgres | ~4–6 conexões por turno de `/chat`. Sem evidência de gargalo |
| Gating de tools por configuração | 24 tools sempre ligadas; degrada seleção no fallback Ollama. Revisar quando lembretes/voz somarem tools |
| `/health` com checks concorrentes | 6 checks síncronos × 3 s bloqueiam uma thread |
| Compose profile Ollama | Conveniência |
| Empacotamento para terceiros | Docker + OAuth Windmill + QR Evolution é a maior barreira para uma "pessoa comum"; fora de foco enquanto o EVI é assistente de um usuário técnico |

## Cortado

| Item | Motivo |
|------|--------|
| **MCP servers isolados** | Resolve restart isolado — problema que o projeto não tem. Adiciona processos, latência e superfície de falha |
| **Llava + Whisper locais** | Incompatível com GTX 1060 3 GB (`OLLAMA_MAX_LOADED_MODELS=1`). A parte de áudio foi reaberta via Gemini na Etapa 21; visão continua cortada |
| **Cache Redis de embeddings** | Otimização sem medição |
| **Adapter WhatsApp Meta/Twilio** | A Business API proíbe exatamente este caso de uso (chatbot de uso geral) desde 15/01/2026 |
| **Dev bridge** | Removido em 12/08/2026 (`evi-remove-dev-bridge`). Use `ssh` |
