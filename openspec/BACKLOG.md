# EVI OpenSpec backlog

**Source of truth for requirements:** `openspec/specs/`  
**One active change at a time:** `openspec list` must be empty before `openspec new change`.  
**O porquê de cada item:** [`specs/roadmap.md`](specs/roadmap.md) · revisão de produto:
[`docs/ux-review-2026-10.md`](../docs/ux-review-2026-10.md)

## Fila atual — "de avisa para resolve" (20 Out 2026)

Origem: [`docs/drafts/brainstorm-assistente-2026-10-20.md`](../docs/drafts/brainstorm-assistente-2026-10-20.md)
(rascunho; decisões do usuário na §5). **Ordem por consumo de LLM** (OpenRouter/Gemini), do menor
para o maior, respeitando dependências. Verify de todos usa `evi-sim --llm fill` (`evi-test-llm-budget`).

| # | Change | Status | LLM (OpenRouter/Gemini) | Resumo |
|---|--------|--------|-------------------------|--------|
| 60 | `evi-test-llm-budget` | **Done** (2026-10-20) | 0 (reduz o dos testes) | `evi-sim --llm fill`, cache do `llm-eval` |
| 61 | `evi-contact-policy` | **Done** (2026-11-07) | 0 | Política por contato/grupo (`contact_policy`): portão de ingestão no webhook, guarda de envio (também no provider), comandos `para de ler`/`volta a ler`/`libera o grupo`/`/privacidade` com confirmação `p1:`, apagar dados guardados só com segunda confirmação (`purged_at` impede o log refazer); grupos fora por padrão |
| 62 | `evi-contact-identity` | **Done** (2026-11-07) | 0 | Identidade validada do contato: `kind`, `phone_e164` único (9º dígito BR), `name_norm`, `dup_of`; busca única em SQL com pessoa antes de grupo; `/contatos duplicados` com fusão confirmada por botão; migração `evi-contacts audit/apply`; SIM-CID-01 |
| 63 | `evi-conversation-search` | **Done** (2026-11-07) | 0 | Tool somente leitura `search_whatsapp_conversation`: termo sem acento/caixa na timeline local, trechos com data/hora e contexto ±1, resolução só local (sem Evolution), bloqueio de leitura checado antes de ler, texto de terceiros delimitado, resposta ≤ 3000; seção no relatório semanal; SIM-CSR-01/02/03 |
| 64 | `evi-backup-restore` | **Done** (2026-11-07) | 0 | Backup diário cifrado (GPG, chave pública no host) de `evidb` (inclui Evolution), `windmill`, globals, `contact_memory`, `EVI_WORKSPACE` e `.env`; retenção 7+4; verificação semanal de integridade e restauração completa só com `--verify-key` informada na hora; timers de usuário; alerta do watchdog (> 36 h ou verify falho); F13 fechado. Execução real: 25 MB em 9 s, restauração em 9 s |
| 65 | `evi-answer-validation` | **Done** (2026-11-07) | verificador 0; juiz opt-in (OpenRouter ZDR, ~US$ 0,002/julgamento) | Verificador determinístico em `shadow` (`action_without_tool`, `unsourced_date/number`, só o tipo no `turn_log.validation`); `rewrite` desligado por padrão; juiz amostral de outra família (desligado por padrão, `EVI_ANSWER_JUDGE_RATE`); IC de Wilson e `--min-lower-bound` nas avaliações; `llm-eval label-sheet/kappa`; `llm-eval answer` (26/26, IC95 87–100 %); seção "Validação das respostas" no relatório semanal. **Decisão pendente do usuário**: ligar o juiz e, após ≥ 14 dias em shadow com auditoria de até 40 turnos, o `rewrite` |
| 66 | `evi-study-calendar` | **Done** (2026-11-07) | 0 (embedding local) | Grade CSV pelo Telegram (`/grade`, `/grade modelo`) → agenda secundária "Estudos" (`EVI_STUDY_CALENDAR_ID`; publicar e remover só com confirmação `s1:`, reimportar é idempotente); scripts Windmill `update_event`/`delete_event`; material por documento/foto associado à aula, com dedupe por hash e texto de PDF/DOCX/PPTX indexado no RAG (`sem_indice` se o embedding falhar); 📚 Estudos no briefing, lembretes de prova/entrega (7 d e 1 d) e `/estudos`; `estudos.tar.gpg` no backup; SIM-STUDY-01/02; F54–F60. **Pendências do usuário**: criar a agenda, definir o ID, implantar os scripts e rebuild do `agent-api` |
| 80 | `evi-notify-endpoint` | **Done** (2026-11-30) | 0 | `POST /notify` com `X-Api-Key`: ferramentas locais (orquestrador do dia, monitor de estabilidade, modo jogo) avisam o usuário no Telegram com `🔔 <origem>`, sem LLM, sem memória e sem `parse_mode`; limite por origem (`EVI_NOTIFY_RATE_PER_HOUR`, padrão 20/h, 429 não conta); `notify.jsonl` sem o texto; 422/429/502/503 distintos; F61–F64. **Validação em uso real**: ≥ 95 % entregues e ≤ 1 429/dia em 7 dias |
| 81 | `evi-whatsapp-isolation` | **Done** (2026-12-01) | 0 (o modo `resumo` reusa o resumo com cache) | Orquestrador sem texto do WhatsApp: `GET /whatsapp/pending` (fatos por código: ref HMAC, nome só se salvo pelo usuário, horas), `POST /whatsapp/deliver` (conversa ou resumo entregue ao usuário no Telegram, `.txt` acima de 3500 caracteres; recibo sem conteúdo; recusas antes de ler), nome sanitizado nas pendências (F65/E6), 500 fixo e `api_tools.jsonl` sem valores no `/run-task` (F68/E2/E3). **Validação em uso real**: ≥ 95 % entregas ok e nenhuma leitura de texto do WhatsApp pelo orquestrador em 7 dias |
| 82 | `evi-painel-whatsapp-perfil` | **Done** (2026-12-03) | 0 | Painel local do Windows no repositório (`painel/`) e `GET /painel/whatsapp/pending` com `X-Api-Key` + `X-Painel-Key`: as pendências mais o nome do perfil saneado (só sem nome salvo) e o número mascarado, para o painel mostrar `~Nome`; `/whatsapp/pending` e o MCP do orquestrador não mudam (F69/F70). **Validação em uso real**: ≥ 95 % das chamadas da rota com 200 e nenhuma fora do ritmo do painel em 7 dias |
| 67 | `evi-capability-gaps` | Proposto ([`queued/`](queued/)) | ~0 (tool no turno existente) | Lacunas registradas sem restrição inventada; 🧩 no relatório; exportar para `proposals-inbox/` |
| 79 | `evi-study-manage` | Proposto ([`queued/`](queued/)) — **executar antes do #68** (que migra as confirmações `s1:`) | 0 | Gerir a grade sem reenviar o `.csv`: `/grade` (visão por disciplina), `/grade <disciplina>`, `/grade publicar` (rascunhos órfãos), `/grade apagar <disciplina> [dd/mm]`, `/grade sem aula`, `/grade descartar rascunhos`; pergunta 🗑/↩ `s1:`, só `event_id` próprio, ≤ 40 por toque |
| 68 | `evi-approval-inbox` | Proposto ([`queued/`](queued/)) | 0 | Caixa de aprovação única (`proposals`), `/pendentes`, expiração, níveis de autonomia, API |
| 69 | `evi-meeting-prep` | A propor | 0 (determinístico) | Ficha 30 min antes do evento: quem é, últimas conversas, pendências |
| 70 | `evi-direct-answers` | **Depois da medição do #65** | 0 | Atalho sem LLM para agenda, tarefas e pendências (ver roadmap, "Futuro — do artigo KDMiLe 2025"); só se p95/erros do chat justificarem |
| 71 | `evi-incoming-requests` | A propor | juiz só no ambíguo (padrão = gatilho) | Pedido recebido no WhatsApp → proposta "tarefa + resposta confirmando" |
| 72 | `evi-reply-drafts` | A propor | 1 chamada por rascunho **pedido** | Rascunho de resposta WhatsApp (`wa.me`) e e-mail (Gmail drafts), via caixa de aprovação |
| 73 | `evi-direct-send` (fase 1) | A propor | 0 no envio | Envio WhatsApp + e-mail aprovando cada um; libera com aprovação sem edição ≥ 70 % no #72 |
| 74 | `evi-study-summaries` | A propor | por toque em [resumo] | Resumo de material/aula, plano de ensino → prazos, revisão |
| 75 | `evi-capture-forward` | A propor | por item enviado (visão) | Encaminhar/foto → tarefa, lembrete, boleto |
| 76 | `evi-workshop-sandbox` | A propor | por job pedido (Haiku 5.5 ZDR, ~US$ 0,02/job) | Oficina em container, só arquivos/CLI, orçamento próprio |
| 77 | `evi-gap-to-proposal` | A propor | por exportação | Lacuna → rascunho de change gerado na oficina |
| 78 | `evi-night-shift` | A propor | lote diário (maior consumo) | Preparar de madrugada o que o dia pede; relatório "o que fiz por você" |
| — | `evi-console` | Futuro | 0 | Interface desktop/Android (PWA + Mini App), sobre a API |

## Fila anterior (revisões de produto — 10 e 18 Out 2026)

A base está fechada (Etapas 12–14, 17). A fila agora prioriza o que o usuário
percebe: o EVI passar a chegar até a pessoa em vez de esperar ser perguntado.
Antes, dois changes de verificação (V1, V2) para que tudo o que vem depois seja
validado em simulação fiel e medido no uso real. Em ordem — um por vez.
Changes já propostos por completo aguardam em [`queued/`](queued/README.md).

| # | Change | Etapa | Status | Resumo |
|---|--------|-------|--------|--------|
| 45 | `evi-sim-harness` | V1 | **Done** (2026-10-10) | Simulação do sistema montado: imagem de produção, poller/webhook reais, LLM real, scripts Windmill reais; falsos só nas bordas e no relógio. Cenários de uso real, falha e injeção; record/replay na CI |
| 46 | `evi-usage-validation` | V2 | **Done** (2026-10-10) | Validação com base no uso real: `turn_log`, sinais de resultado, relatório semanal com linha de base, sonda somente-leitura, falha real → cenário de simulação |
| 40 | `evi-morning-briefing` | 18 | **Done** (2026-10-10) | Briefing matinal determinístico no Telegram; responder age sobre os itens; falha parcial visível. Inclui delimitação de conteúdo externo (parte mínima do #37) |
| 41 | `evi-reminders` | 19 | **Done** (2026-10-10) | Lembretes com horário e recorrência disparados pelo próprio EVI (loop in-process); adiar/feito por resposta |
| 42 | `evi-reply-debts` | 20 | **Done** (2026-10-10) | Troca "compromissos" (0/37 confirmados) por: esperando sua resposta (determinístico), promessas suas, combinados com data |
| 43 | `evi-voice-input` | 21 | **Done** (2026-10-10) | Áudio do usuário no Telegram/controle WhatsApp → transcrição via Gemini |
| 44 | `evi-perceived-reliability` | 22 | **Done** (2026-10-10) | Watchdog externo, `/ajuda`, ack imediato em tool lenta, aviso de OAuth expirado |
| 37 | `evi-prompt-injection-model` | 23 | **Done** (2026-10-11) | Confirmação de tool destrutiva, allowlist por origem do turno, corpus adversarial |
| 38 | `evi-background-execution` | 24 | Condicional (pulado em 2026-10-11) | Tarefas longas desacopladas; abrir só se o ack do #44 não bastar |
| 47 | `evi-promise-context` | 25 | **Done** (2026-10-13) | Promessas avaliadas com contexto e atraso (padrão = gatilho, LLM OpenRouter ZDR = juiz, 96% nos casos reais); `llm_structured`; avaliador de LLM; canais fora das dívidas; dedupe da Evolution |
| 49 | `evi-security-review` | 27 | **Done** (2026-10-13) | Modelo de ameaças, checklist ASVS/LLM, registro de achados; F1 já achado: `agent-api` aberto na LAN/tailnet sem chave; guardas de regressão na CI |
| 48 | `evi-contact-knowledge` | 26 | **Done** (2026-10-13) | Perfil de contato estruturado (Fatos/Em aberto/Notas) por incremento com evidência; timeline com os dois lados; identidade `@lid`↔telefone; LLM OpenRouter ZDR |
| 50 | `evi-contact-names` | 28 | **Done** (2026-10-13) | Agenda Google (People API, só leitura) sincronizada diariamente; nome do usuário nunca sobrescrito; pergunta semanal das conversas ativas sem nome |
| 51 | `evi-ux-review` | 29 | **Done** (2026-10-13) | Revisão curta de usabilidade: nenhum marcador `«externo»` ao usuário (duas renderizações), briefing em HTML pessoa-primeiro com `+N` acionável e teto de linhas, fechamentos v2 nas dívidas |
| 52 | `evi-source-health-alerts` | 30 | **Done** (2026-10-18) | Sonda/watchdog do WhatsApp, selo de fonte fora no topo do briefing, aviso de OAuth com a saída definitiva |
| 53 | `evi-briefing-buttons` | 31 | **Done** (2026-10-18) | Botões inline nos itens do briefing e 👍/👎 |
| 54 | `evi-whatsapp-summary-cache` | 32 | **Done** (2026-10-18) | Resumo de WhatsApp do cache (p95 < 5 s) |
| 55 | `evi-discovery-tips` | 33 | **Done** (2026-10-18) | Dica rotativa no briefing; prévia da noite às 21h |
| 56 | `evi-awaiting-their-reply` | 34 | **Done** (2026-10-18) | Quem não respondeu você (follow-up) no briefing de segunda |
| 57 | `evi-scheduled-tasks` | 35 | **Done** (2026-10-18) | Tarefas agendadas em linguagem natural, só leitura |
| 58 | `evi-extraction-precision` | 36 | **Done** (2026-10-20) | Dívida de resposta mais precisa (vocabulário v3, aceno, juiz LLM só no ambíguo, contexto "você: …"), juiz de tarefa sem data, reações 👍/👎 do Telegram como feedback |
| 60 | `evi-test-llm-budget` | 38 | **Done** (2026-10-20) | Testes gastam o mínimo de LLM: `evi-sim --llm fill` (cassete serve o que não mudou, append-only), relatório real × servido, cache do `llm-eval`; regra de Verify passa a `--llm fill` |
| 59 | `evi-task-complete` | 37 | **Done** (2026-10-20) | Concluir tarefas do Google Tasks por conversa (`complete_tasks`, "todas menos X"), IDs curtos no `list_tasks` |

## Itens da revisão de segurança (2026-10-13)

Do [`docs/security/findings.md`](../docs/security/findings.md); abrir como change só se/quando fizer sentido:
F13 backup diário (`pg_dump` evi/windmill/evolution + teste de restore); F18 `agent-api` sem root;
F20 `/jobs/import-contacts` restrito a diretórios montados; F22 `wrap_external` no resumo diário com LLM;
F11 (Calendar) escopos mínimos; nomes em `pending_commitments.source_label` (combinados criados quando o contato era só número continuam mostrando o número após a sincronização da agenda). Segurança: F5, F6, F10, F12, F26 corrigidos e F9/F11 aceitos em 2026-10-19; sem ação de usuário aberta.

**Revisão de UX (2026-10)** — achados P3 de [`docs/ux/review-2026-10.md`](../docs/ux/review-2026-10.md) não corrigidos no change `evi-ux-review`:

- Briefing da noite: prévia de amanhã antes das dívidas do dia (achado 11).
- Lembrete sem a dica "responda: feito · adia 1h" (achado 12).
- `/ajuda` sem "respondido N", "nomeia N", "dispensa N" e sem a frase do `+N` (achado 13).
- `list_reply_debts` (tool → LLM) ainda com idade em horas ("há 30 h"); usar `ux_format.short_age` (achado 14).
- Botões inline do Telegram (confirma/dispensa por item) — recomendação, fora de escopo (achado 15).
- `confirmar`/`dispensar` sobre a lista de pendentes usam o id do compromisso como número do item; um snapshot por lista (como o do briefing) daria numeração 1..N estável.

## Resultados de validação em uso real

- 2026-10-18 — `evi-reminders`: 0 lembretes criados até 17/10 (limiar ≥ 3) — recurso não descoberto; `evi-voice-input`: 0 turnos por voz (limiar ≥ 3) — idem. Sem falha técnica. Ver [`docs/product-review-2026-10-18.md`](../docs/product-review-2026-10-18.md) (P3: descoberta no briefing).
- 2026-10-18 — prévia (janela fecha 24/10): briefing respondido 2/8 dias (limiar 50 %); dívidas de resposta 14 % (limiar 30 %); promessas 0/16 (todas dispensadas pela reavaliação). WhatsApp desconectado 14–18/10 sem alerta e OAuth Google expirado em 18/10 (ciclo de 7 dias) — P0 da revisão.

**Deferido / cortado:** ver [`specs/roadmap.md`](specs/roadmap.md).

---

# Histórico

## Série WhatsApp (arquitetura revisada — jun 2026)

Substitui `evi-whatsapp-reply` (cancelado) por review multicanal + canal de controle WhatsApp.

| # | Change | Tipo | Resumo |
|---|--------|------|--------|
| 1 | `evi-as-built-baseline-v2` | Done | Arquivado 2026-06-06 |
| 2 | `evi-whatsapp-observability` | Done | SCN-WA-13..15 em spec + `evi-test evolution` |
| 3 | `evi-whatsapp-group-ops` | Done | `docs/evolution.md` seções whitelist + control |
| 4 | `evi-commitment-review-multichannel` | Done | `services/commitment_review/` |
| 5 | `evi-commitment-audit` | Done | `source_chat`, `list_scheduled_today` |
| 6 | `evi-whatsapp-control-chat` | Done | `EVI_WHATSAPP_CONTROL_JIDS`, prefixo `[EVI]` |
| 7 | `evi-whatsapp-llm-extract` | Done | Arquivado 2026-06-06; SCN-WA-16 |
| 8 | `evi-windmill-list-events-spec` | Done | Arquivado 2026-06-06; `evi-test calendar-list` |
| 9 | `evi-dx-openspec-refresh` | Done | Arquivado 2026-06-06; rules + cleanup |

**Nota:** Itens #2–6 foram implementados no commit `547667e` sem archives OpenSpec separados (código + specs em `openspec/specs/`).

### Cancelado

| Change | Motivo |
|--------|--------|
| `evi-whatsapp-reply` | Ack automático no chat de origem não desejado; substituído por canal de controle + audit |

## Etapa 4 — ops (completa)

| # | Change | Status | Notas |
|---|--------|--------|-------|
| 10 | `evi-long-memory-architecture` | Done | Arquivado 2026-06-06; spec `data-long-memory` |
| 11 | `evi-agent-health-deep` | Done | Arquivado 2026-06-06; GET /health SCN-API-02 |
| 12 | `evi-prometheus-metrics` | Done | Arquivado 2026-06-06; `/metrics` SCN-OPS-03 |
| 13 | `evi-github-actions-smoke` | Done | Arquivado 2026-06-06; `.github/workflows/ci.yml` |
| 14 | `evi-rag-tier2-live` | Done | Arquivado 2026-06-06; `evi-test rag --live-qdrant` |

## Etapa 4.5 — bugfix + DX (completa)

| # | Change | Status | Notas |
|---|--------|--------|-------|
| — | `evi-telegram-audit-fix` | Done | LLM persist/audit; fixtures `windmill/`; `docs/testing.md` |

## Etapa 5 — memória longa (completa)

Spec: [`openspec/specs/data-long-memory/spec.md`](specs/data-long-memory/spec.md)

| # | Change | Fase | Status | Notas |
|---|--------|------|--------|-------|
| 15 | `evi-contact-filesystem-memory` | 5a | Done | `contact_filesystem.py`, ingest no webhook |
| 16 | `evi-daily-summary-windmill` | 5a | Done | `daily_summary.py`, `/jobs/daily-summary`, Windmill cron |
| 17 | `evi-conversation-graph-neo4j` | 5b | Done | Neo4j profile `graph`, `graph_tool.py`, `graph_sync.py` |

**Fora do repo:** Graphiti MCP. **Outros deferidos:** MCP isolado, multimodal — `openspec/specs/roadmap.md`

## Etapa 6 — arquitetura modular (completa)

Spec: [`openspec/specs/providers/spec.md`](specs/providers/spec.md)

| # | Change | Status | Notas |
|---|--------|--------|-------|
| 18 | `evi-modular-architecture` | Done | `agent/llm.py`, `agent/integrations/`, `agent/messaging/`; commit `1edef57` |
| 18.1 | `evi-windmill-client-inversion` | Done | Lógica HTTP para `integrations/windmill.py`; `windmill_client.py` virou shim; commit `4097f86` |
| 18.2 | `evi-commitment-capture-notify` | Done | `commitment_capture_notify.py`; notify control JID ao capturar; commit `4097f86` |
| 18.3 | `evi-providers-spec-sync` | Done | `openspec/specs/providers/spec.md`; AGENTS.md + BACKLOG.md; commit `4097f86` |

## Etapa 7 — cobertura e DX

| # | Change | Status | Notas |
|---|--------|--------|-------|
| 19 | `evi-test-coverage-gap` | Done | 25 new tests; `telegram_notify.py` re-exports from `digest.py`; commit `6635c94` |
| 20 | `evi-ci-extended` | Done | CI: ruff lint + Tier-2 offline features; 11 ruff violations fixed; commit `6635c94` |
| 21 | `evi-daily-summary-tz-fix` | Done | `_today_str()` usa `ZoneInfo(EVI_TIMEZONE)`; commit `6635c94` |

## Etapa 8 — WhatsApp productivity

| # | Change | Status | Notas |
|---|--------|--------|-------|
| 22 | `evi-confirm-all` | Done | `_CONFIRM_ALL`/`_DISMISS_ALL` + `_get_all_pending_ids()`; commit `6635c94` |
| 23 | `evi-extraction-expand` | Done | `_resolve_date`/`_resolve_time` com hoje, semana, weekdays PT, meses, períodos; commit `6635c94` |

## Etapa 9 — memória inteligente

| # | Change | Status | Notas |
|---|--------|--------|-------|
| 24 | `evi-daily-summary-llm` | Done | `_llm_summarize()` quando `EVI_DAILY_SUMMARY_LLM=true`; commit `6635c94` |
| 25 | `evi-profile-auto-update` | Done | `profile_updater.py`; integrado em `whatsapp_control` + `telegram_handler`; commit `6635c94` |

**Deferred (roadmap):** Compose Ollama profile, adapter WhatsApp Meta/Twilio, pool de
conexões Postgres, gating de tools — ver [`specs/roadmap.md`](specs/roadmap.md).
Auth deixou de ser deferida: virou parte do #31 (Etapa 12).

## Etapa 10 — autonomia + memória de contatos (17 Jun 2026)

| # | Change | Status | Notas |
|---|--------|--------|-------|
| 26 | `evi-contact-learning` | Done | Arquivado 2026-06-17; contact tools, backfill, discovery, registro Postgres, replay de commitments — spec `data-long-memory` SCN-MEM-06..10 |
| 27 | `list_calendars` LangGraph tool | Done | Registrado em `agent/tools/calendar_tool.py`/`registry.py` junto do commit `bd012bf` |
| 28 | Heartbeat + background LLM tiers | Done | `services/heartbeat.py`, `build_background_llm()`; commit `bd012bf` |
| 29 | Session lane queue + slash commands | Done | `services/session_lane.py`, `services/chat_commands.py`; commit `bd012bf` |

## Etapa 11 — dev bridge multi-CLI (1 Ago 2026)

| # | Change | Status | Notas |
|---|--------|--------|-------|
| 30 | `evi-dev-bridge-multi-cli` | Done | Arquivado 2026-08-01; corrige bug approve=plan (nunca aplicava mudanças), generaliza para `agent/devcli/` (Claude Code CLI default), spec nova `dev-bridge` |

## Etapa 12 — runtime hardening (12 Ago 2026)

Revisão geral do sistema em 2026-08-12 encontrou três itens marcados **Done** que
não funcionam como descrito (dev bridge no container, fuso na tabela de datas,
comparação do heartbeat) e a base sem isolamento de sessão nem auth efetiva.
Roadmap reordenado: [`specs/roadmap.md`](specs/roadmap.md). Nada de feature nova
antes do #31.

| # | Change | Status | Notas |
|---|--------|--------|-------|
| 31 | `evi-runtime-hardening` | Done | Arquivado 2026-08-12. Isolamento de sessão (+ 3 vazamentos correlatos: `_on_trim` pegajoso, `_reset_session` ignorando o arg, `/insight` global), auth nos 4 endpoints sem `Depends` + `EVI_REQUIRE_API_KEY`, serviços de dados em `127.0.0.1` (PG→5433, Qdrant com API key), `now_local()` no `_calendar_block`, deps pinadas (LangChain 0.3→1.3.15 validada), `build_background_llm` sem mutar env, `soft_fail` em 35 sites. Também corrigiu `test_session_lane_serializes`, que passava por timeout de barrier |

## Etapa 17 — import de agenda (12 Ago 2026)

| # | Change | Status | Notas |
|---|--------|--------|-------|
| 39 | `evi-contact-vcard-import` | Done | Arquivado 2026-08-12. ~1000 dos 2553 contatos apareciam só como número: o WhatsApp nunca envia os nomes da sua agenda, só o `pushName` que a própria pessoa escolheu. Parser vCard + casamento por `DDD + últimos 8 dígitos` (valida o nono dígito brasileiro; 1192 contatos reais → 1191 chaves, zero colisões). Job local, dry-run por padrão, `pushName` vira alias. |

## Etapas 13–14 — correção e testes (12 Ago 2026)

Fila da revisão de 2026-08-12, concluída exceto #37/#38 (reescopados).

| # | Change sugerido | Etapa | Resumo |
|---|-----------------|-------|--------|
| 32b | `evi-smoke-isolation-fix` | 14.1 | **Done** — arquivado 2026-08-12. O job `container` do #32 falhava na CI (sem `.env`) e, localmente, herdava o `.env` real e subia um segundo poller no bot (25 × HTTP 409). Fecha os dois canais restantes (`env_file: !reset []` + `--env-file /dev/null`) e reescreve a guarda para checar a consequência: a versão anterior testava a chave `env_file`, que o `compose config` nunca emite, e dava `[PASS]` sobre um config vazando. |
| 32 | `evi-container-smoke-ci` | 14.1 | **Done** — arquivado 2026-08-12. Job `container` no CI + `evi-test container`. Reproduz o bug do dev bridge (`[KNOWN]` #33), acha `testing.cli.REPO_ROOT` = `/` (corrigido) e assegura bind/porta. Durante a implementação, rodá-lo sem isolar volumes corrompeu o Postgres de dev — recuperado com `pg_resetwal`; o script agora **aborta** se detectar bind mount de `./data` em escrita. |
| 33 | `evi-remove-dev-bridge` | 13.1 | **Done** — arquivado 2026-08-12. Decisão: **remover**. Nunca executou no container; consertar exigiria repo montado em escrita + CLI de edição, com a fronteira de confiança sendo um JID de WhatsApp. Specs 10→9, smoke 14/14→13/13, `[KNOWN]` do container smoke eliminado. Tabelas `dev_jobs`/`dev_bridge_state` ficam vazias (sem DROP automático). |
| 34 | `evi-tool-result-contract` | 13.2 | **Done** — arquivado 2026-08-12. `ToolResult` + `parse_windmill_result` tolerando os 4 envelopes do Windmill. **Corrigiu bug ativo**: `_tool_succeeded` casava a substring `"criad"` e marcava compromisso como `scheduled` com o agendamento falhando. Scripts Windmill não tocados (adaptador só no agente). |
| 34b | Snapshots estruturados de sessão | 13.2 | Descopado do #34: exige `response_format="content_and_artifact"` do LangChain (conteúdo para o modelo, artifact para o código) — muda assinatura de tool e o ToolNode. Hoje `persist_tool_snapshots` grava `{"raw": prosa}` e o bloco SESSION TOOL SNAPSHOTS não tem ids. |
| 35 | `evi-test-coverage-core` | 14.2–14.7 | **Done** — arquivado 2026-08-12. +62 testes: `telegram_poller` (invariantes do loop), `evolution_client` (envio, echo guard, limite de contatos), `db` contra Postgres real (migrações, dedupe `ON CONFLICT`, transições de status), `main.py` (webhook Evolution). Postgres efêmero como service na CI. `calendar_tool`/`auth`/`session_lane` já cobertos em #31/#34. |
| 36 | `evi-small-correctness` | 13.3–13.5 | **Done** — arquivado 2026-08-12. Retry + motivo visível nos envios Telegram/WhatsApp, heartbeat sempre-verdadeiro, eviction do `evolution_seen_ids.json`. Promovido à frente da fila: `evi-telegram-verify.sh` falhou em produção porque uma instabilidade de rede de ~2 min fez `send_telegram_message` descartar a resposta em silêncio |
| 37 | `evi-prompt-injection-model` | 15 | **Reescopado em 2026-10-10** — delimitação de conteúdo externo foi para o #40; o restante (confirmação de tool destrutiva, allowlist por origem, corpus adversarial) está na fila atual. |
| 38 | `evi-background-execution` | 16 | **Reescopado em 2026-10-10** — ack imediato foi para o #44; o restante está na fila atual. |

**Cortado do roadmap** (motivos em [`specs/roadmap.md`](specs/roadmap.md)): MCP servers
isolados, multimodal Llava/Whisper, cache Redis de embeddings.
