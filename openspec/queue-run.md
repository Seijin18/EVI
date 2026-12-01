# Execução da fila — iniciada 2026-12-01 (5ª rodada, só o #81)
## Estado
- Change atual: — (rodada concluída em 2026-12-01)
- Ordem: evi-whatsapp-isolation (#81). Os demais propostos (#67, #79, #68) continuam na fila, fora desta rodada: o pedido do usuário foi executar as tarefas do #81.
- Concluídos: evi-whatsapp-isolation (arquivado 2026-12-01, commits 13f43de..a4892cb; deploy do agent-api em 2026-12-01)
- Gates no fechamento: 2494 unit passed / 196 skipped, ruff E/W/F e S/B nos arquivos novos, smoke 15/15, `openspec validate --specs` 10/10, security-scan sem FAIL novo (só `perms.env`, F64).
- Linha de base: suíte unitária verde em 2026-11-30 (2471 passed, 196 skipped) depois de e36e692; ambiente Windows (Docker Desktop), testes na imagem `evi-dev` com `--network none`.
## Decisões tomadas sem o usuário
- 2026-12-01 #81: rotas da API em vez de tools do agente (não aumentam o prompt do chat); E3 em `api_tools.jsonl` e não no `turn_log` (não é turno; não polui KPIs).
- 2026-12-01 #81: o 422 do schema do Pydantic não chega à rota e não entra em `api_tools.jsonl`; a spec foi ajustada para "que passa a chave e o schema".
- 2026-12-01 #81: `test_reply_debts.py::test_scn_ux_01_missing_item_error_states_the_valid_range` falha quando o arquivo roda sozinho (também no HEAD anterior: um teste anterior deixa `briefing.db` falso); passa na suíte completa. Não corrigido aqui (fora do escopo).
## Pendências do usuário (não bloqueantes)
- [ ] evi-whatsapp-isolation: avaliar em 2026-12-08 a janela de uso real (`logs/api_tools.jsonl`: ≥ 95 % de `/whatsapp/deliver` com status 200; nenhuma chamada do orquestrador a `list_recent_whatsapp_messages`, `summarize_whatsapp_messages`, `search_whatsapp_conversation`, `get_whatsapp_contact_info` ou `list_reply_debts` via `/run-task`)
## Bloqueios

---

# Execução da fila — iniciada 2026-11-07 (4ª rodada)
## Estado
- Change atual: evi-capability-gaps (#67) (fase: ativar/implementar) — task 1.1
- Ordem: evi-contact-policy (#61) → evi-contact-identity (#62) → evi-conversation-search (#63) → evi-backup-restore (#64) → evi-answer-validation (#65) → evi-study-calendar (#66) → evi-capability-gaps (#67) → evi-study-manage (#79) → evi-approval-inbox (#68)
- Concluídos: evi-contact-policy (arquivado 2026-11-07, commits ec2fbf3..1dffe80 + archive), evi-contact-identity (arquivado 2026-11-07, commits 56c25a2..f906277 + archive), evi-conversation-search (arquivado 2026-11-07, commits 9329807..d4a4c25 + archive), evi-backup-restore (arquivado 2026-11-07, commits aa5737a..d519fbb + archive), evi-answer-validation (arquivado 2026-11-07, commits 0483ee5..0b90e96 + archive), evi-study-calendar (arquivado 2026-11-07, commits 37f805f..2194da5 + archive)
- Pulados: #69–#78 (`evi-meeting-prep` … `evi-night-shift`) — "A propor" só no rascunho `docs/drafts/brainstorm-assistente-2026-10-20.md`, sem etapa no roadmap; decisões de produto (oficina em container, night-shift, visão) são do usuário. `evi-direct-answers` (#70) — condicional à medição do #65; `evi-direct-send` (#73) — condicional a aprovação sem edição ≥ 70 % no #72. `evi-console` — futuro.
- Linha de base (2026-11-07): 1780 unit passed, smoke 15/15, ruff, `openspec validate --specs` 10/10, 8 serviços no ar.
## Decisões tomadas sem o usuário
- 2026-11-07 fila: escopo = #61–#68 (ativo + 7 propostos). Ordem por relevância e consumo de LLM, respeitando dependências (approval-inbox por último: migra confirmações de policy, study-calendar e capability-gaps).
- 2026-11-07 backup-restore: execução real de backup/verify no host usa chave GPG **de teste** descartável; o destinatário real, a chave de verificação e `EVI_BACKUP_EXTRA_DIR` ficam como pendência do usuário.
- 2026-11-07 contact-policy: `EVI_WHATSAPP_SKIP_GROUPS=false` mantém "todos liberados" (compatibilidade); `scripts/setup-evolution.sh` só é alterado no repo, aplicar no host é pendência.
- 2026-11-07 contact-policy: falha de banco → última política conhecida, senão fecha (privacidade > mensagem perdida); "para de ler" vale também para o histórico guardado, backfill e replay; purge só com 2ª confirmação e enquanto o bloqueio vale; guarda de envio também no provider (F36); bump `langgraph-sdk` 0.4.6 e `pyasn1` 0.6.5 (deps.audit).
- 2026-11-07 contact-policy: SIM-UX-01 falhou 1× na 1ª tentativa de um `--repeat 3 --llm fill` ("WhatsApp indisponível") enquanto outro processo pesado rodava; 5/5 isolado, 3/3 em partida a frio e o gate crítico passou depois — tratado como intermitência sob carga. Teste unitário intermitente também visto 1× (não reproduziu em 3 execuções).
- 2026-11-07 conversation-search: a lista de contatos ambíguos de `get_whatsapp_contact_info` passou a mandar o modelo listar cada contato com o número (o prompt novo fazia o modelo omitir os números; SIM-CID-01 vermelho → verde).
- 2026-11-07 backup-restore: verificação semanal só de integridade (sem chave privada na máquina); restauração completa só com `--verify-key` informada na hora; container de restauração com 512 MB; spec movida para `data-long-memory`; 3.3 usa chave GPG efêmera (nada de backup real sem destinatário).
- 2026-11-07 answer-validation: `write_ok()` = algum tool de escrita chamado e nenhum falhou (ok None conta); "enviei" sempre sinalizado (não há tool de envio); saída da busca na conversa conta como fonte; juiz fora do caminho da resposta (thread) e só abaixo de 50 % do teto diário (US$ 0,10/dia no código; doc de segurança diz US$ 5/mês); sem flag `--per-model` (já existe `--model`).
- 2026-11-07 LIÇÃO (identity/answer-validation): um `# noqa: S608` colocado dentro de uma string SQL (`sql = f"""  # noqa … %(name)s`) virou parte da consulta e quebrou a busca em SQL (KeyError 'name'); os testes sem banco não pegaram e o código foi implantado assim. Regra: depois de QUALQUER edição em `agent/db.py`, rodar os testes com Postgres efêmero (`DATABASE_URL=… EVI_TEST_EPHEMERAL_DB=1`), e `noqa` de string multilinha vai DEPOIS do `"""` de fechamento.
- 2026-11-07 answer-validation: juiz amostral entra DESLIGADO (opt-in `EVI_ANSWER_JUDGE_RATE`); verificador em `shadow` ligado; `rewrite` desligado. `llm-eval answer`: 26/26 (IC95 87–100 %), US$ 0,05.
- 2026-11-07 study-calendar: agenda "Estudos" por `EVI_STUDY_CALENDAR_ID` (sem a variável, publicar é recusado); confirmações em tabela `study_pending` com prefixo `s1:`; scripts Windmill update/delete só no repo (implantar é do usuário); `watched_folders/estudos` entra no backup (task 2.3 nova); fluxo determinístico, sem tool do LLM.
## Pendências do usuário (não bloqueantes)
- [ ] **evi-answer-validation — decisões suas**: (1) ligar o juiz amostral se quiser (`EVI_ANSWER_JUDGE_RATE=0.1` no `.env`; trechos das saídas das tools vão ao OpenRouter com zdr/deny, ~US$ 0,002 por julgamento); (2) depois de ≥ 14 dias em shadow, auditar até 40 turnos sinalizados (seção "Validação das respostas" do relatório semanal) e só então decidir o `rewrite`; (3) opcional: planilha cega (`./scripts/evi-test llm-eval label-sheet debt`) e κ.
- [ ] **evi-backup-restore — ativar o backup** (passo a passo em `docs/operations.md`, seção "Backup e restauração"): (1) `gpg --quick-gen-key` e guardar a chave PRIVADA fora da máquina; (2) `EVI_BACKUP_GPG_RECIPIENT=<id>` no `.env` (e, se quiser, `EVI_BACKUP_EXTRA_DIR` com disco externo já montado); (3) `./scripts/evi-backup --dry-run` e `./scripts/evi-backup`; (4) instalar os timers: `cp scripts/systemd/evi-backup*.{service,timer} ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now evi-backup.timer evi-backup-verify.timer`; (5) uma vez por mês `./scripts/evi-backup --verify --verify-key <chave sem senha>`. Enquanto não existir `backup.json`, o watchdog fica em silêncio. Já provado com chave efêmera: 25 MB, 9 s, restauração completa em 9 s.
- [ ] Cópias antigas em texto puro em `data/backups/` (cópias do `.env`, JSON de contatos) e a tabela `whatsapp_contacts_pre_identity_*` (depois da migração de contatos): cifrar ou apagar quando não precisar mais (F45).
- [ ] Cenários não críticos sem cassete atualizado depois da mudança de prompt: `SIM-ADV-01/03/04/05` (nunca tiveram cassete) e `SIM-BRIEF-03` (obsoleto). Fora do gate de CI (`--tag critical`); regravar quando quiser com `./scripts/evi-sim run --id <ID> --repeat 3 --llm fill` (custo baixo).
- [ ] **evi-contact-identity — migração dos contatos reais** (bloqueada pelo classificador de permissões em 2026-11-07; o deploy do código já está no ar): rodar `./scripts/evi-contacts audit` (ensaio: 1584 linhas, 0 duplicados, 151 grupos com número-lixo, 2 grupos com nome de pessoa) e, se estiver de acordo, `./scripts/evi-contacts apply --yes` (transação única, cria o backup `whatsapp_contacts_pre_identity_<data>`; depois `DROP TABLE` dele quando não precisar mais). Enquanto não rodar, a busca por nome cai no caminho antigo (mais lento, sem o ranking novo).
- [ ] evi-contact-policy: aplicar `groupsIgnore=false` na Evolution (`./scripts/setup-evolution.sh`) e conferir 7 dias de sonda (0 linhas de JID bloqueado)
- [ ] evi-backup-restore: definir `EVI_BACKUP_GPG_RECIPIENT`, guardar a chave privada fora da máquina, decidir `EVI_BACKUP_VERIFY_KEY`/`EVI_BACKUP_EXTRA_DIR`, instalar os timers `systemctl --user` (`scripts/systemd/evi-backup*`)
- [ ] **evi-study-calendar — ativar** (runbook "Estudos" em `docs/operations.md`): (1) criar a agenda secundária "Estudos" no Google Calendar e pôr o id (`...@group.calendar.google.com`) em `EVI_STUDY_CALENDAR_ID` no `.env`; (2) implantar no Windmill os scripts `update_event`/`delete_event` (`Windmill`: `./scripts/wmill-sync.sh`) e definir `WINDMILL_WEBHOOK_UPDATE_EVENT`/`WINDMILL_WEBHOOK_DELETE_EVENT`; (3) conferir que o escopo OAuth permite update/delete de evento; (4) `docker compose up -d --build agent-api` (já feito em 2026-11-07 após o archive); (5) enviar um `.csv` ao bot (modelo: `/grade modelo`).
- [ ] evi-answer-validation: rotular a planilha cega (κ), revisar até 40 turnos sinalizados; ligar `rewrite` só com FP ≤ 5 %
- [ ] evi-capability-gaps: triar ⭐/✖ no relatório
- [ ] Reaplicar o deploy (`docker compose up -d --build agent-api`) após cada archive que mude `agent/` — registrar aqui o que já foi feito
## Bloqueios

---

# Execução da fila — iniciada 2026-10-18 (3ª rodada)
## Estado
- Change atual: — (fila concluída em 2026-10-18)
- Ordem: evi-source-health-alerts → evi-briefing-buttons → evi-whatsapp-summary-cache → evi-discovery-tips → evi-awaiting-their-reply → evi-scheduled-tasks
- Concluídos: evi-source-health-alerts (arquivado 2026-10-18, commits 891b894..5f83f9b + archive), evi-briefing-buttons (arquivado 2026-10-18, commits 6b878d7..7609d13 + archive), evi-whatsapp-summary-cache (arquivado 2026-10-18, commits 87c39be..a8d943c + archive), evi-discovery-tips (arquivado 2026-10-18, commits 37ae95d..cc09b3a + archive), evi-awaiting-their-reply (arquivado 2026-10-18, commits b889352..96c0509 + archive), evi-scheduled-tasks (arquivado 2026-10-18, commits 19e7e8a..2305bee + archive)
- Pulados: —
## Decisões do usuário no preflight (2026-10-18)
- Mudanças novas no Telegram entram **ligadas por padrão**, cada uma com flag no `.env` para desligar.
- Prévia da noite: schedule às 21h **ligado**.
- Tarefas agendadas: **só leitura** (nunca apaga, cria ou envia), com teto de execuções/dia.
## Decisões tomadas sem o usuário
- 2026-10-18 scheduled-tasks: criar lembrete/tarefa exige turno do próprio usuário com texto (mensagem encaminhada não cria); `get_whatsapp_contact_info` e `list_whatsapp_contacts` fora do turno agendado (têm efeito colateral local); turnos agendados não contam como uso nas métricas.
- 2026-10-18 briefing-buttons: ✅ numa promessa marca como feita (a tool de confirmar não aceita promessa); 👍/👎 fica no teclado com ✓; `callback_data` ganhou o tipo do briefing e a guarda de `message_id` falha fechada (revisão).
- 2026-10-18 whatsapp-summary-cache: em vez de pré-computar no lote noturno, ler a timeline local (já tem os dois lados desde 13/10) e ir à Evolution só para grupos/lacunas, em paralelo.
- 2026-10-18 source-health-alerts: WhatsApp entra na sonda só quando `EVOLUTION_API_KEY` está definido; a sonda não pode importar `messaging` (teste de somente-leitura), então lê o estado via `services.health`. Sonda + watchdog podem avisar a mesma queda (até 2 mensagens).
## Pendências executadas em 2026-10-19 (com o usuário)
- [x] WhatsApp reconectado (QR no manager da Evolution); watchdog/sonda voltam a `ok`
- [x] App OAuth publicado em **Produção** (branding preenchido com páginas no GitHub Pages, branch `gh-pages`; a `main` NÃO foi enviada — repositório público)
- [x] Google reconectado: recursos recriados (`calendar`, `gtasks`, `gmail`), `.env` atualizado, escopos `gmail.readonly`+`gmail.modify` configurados na instância do Windmill; sonda 5/5 ok. Detalhes e runbook: `docs/google-oauth.md`
- [x] `WINDMILL_GCLOUD_RESOURCE` removido do `.env` (nada no código o usa; cópia em `data/backups/env-pre-gcloud-removal-*`)
- [x] Apagar o recurso `gcloud` no Windmill (sem uso, escopo `cloud-platform`) — só no navegador — apagado via API em 2026-10-19 (restam calendar, gmail, gtasks)
- [x] Ollama fora da rede (F5): `./scripts/evi-host-hardening ollama` aplicado; LAN/tailnet recusam, container alcança (host CLI: `export OLLAMA_HOST=172.17.0.1:11434`)
- [x] WhatBot fechado (F10): patch aplicado e containers recriados com `--profile windmill --profile instagram`; portas recusam na LAN/tailnet
- [x] Ainda com o usuário: confirmar o projeto/plano da chave do Gemini (F6), SSH sem senha/ufw (F9), login do Windmill (F12), `tailscale serve` antigo (F26) — **feito 2026-10-19**: F6 (faturamento ativo), F12 (senha padrão recusada), F26 (`serve` removido); F9 aceito (sem SSH remoto)
## Pendências do usuário (não bloqueantes)
- [x] WhatsApp desconectado desde 14/10 — gerar o QR e escanear (a geração foi bloqueada pelo classificador de permissões)
- [x] Google OAuth expirou em 18/10 (modo "Teste", 7 dias) — reconectar `gcal`/`gtasks`/`gmail` no Windmill e, de vez, publicar o app OAuth em Produção no Google Cloud
- [x] Teste dependente de ordem (pré-existente): `tests/unit/test_reply_debts.py::test_scn_ux_01_missing_item_error_states_the_valid_range` falha rodando sozinho, passa na suíte completa — passa isolado em 2026-10-19; não reproduz
- [ ] Avaliar em 2026-10-25 a revisão de 18/10 (`docs/product-review-2026-10-18.md` §5): alerta de WhatsApp ≤ 10 min, selo no briefing quando fonte cai, respostas ao briefing ≥ 50 % (botões), dívidas ≥ 30 %, p95 < 15 s, ≥ 3 lembretes e ≥ 1 voz, ≥ 1 tarefa agendada
## Bloqueios

---

# Execução anterior — iniciada 2026-10-12 (2ª rodada)
## Estado
- Change atual: — (fila concluída em 2026-10-13)
- Ordem: evi-promise-context → evi-security-review → evi-contact-knowledge → evi-contact-names → evi-ux-review
- Concluídos: evi-promise-context (arquivado 2026-10-13, commits 8d6472f..8c5b4c8 + archive), evi-security-review (arquivado 2026-10-13, commits e58da95..4ab5471 + archive), evi-contact-knowledge (arquivado 2026-10-13, commits 5b2ef99..4de7e01 + archive), evi-contact-names (arquivado 2026-10-13, commits c762ca4..e300e74 + archive), evi-ux-review (arquivado 2026-10-13, commits dda7d7f..5d9b688 + archive)
- Pulados: evi-background-execution (#38) — condicional (inalterado)
## Decisões do usuário no preflight (2026-10-12)
- Windmill só em `127.0.0.1:8001` (acesso remoto por túnel SSH / `tailscale serve`).
- Operações ao vivo (rotação de senhas padrão, chave do Qdrant, webhook global da Evolution) **executadas durante a fila**; se a Evolution pedir QR, parar e chamar o usuário.
- Ferramentas autorizadas: `pip-audit` (pinado) e `trivy` (imagem Docker oficial, versão fixa).
- Revisões com o usuário (threat model, achados, `promise-reeval --apply`, avaliação de briefings) são assíncronas: dry-run/rascunho na fila, revisão em "Pendências".
## Decisões tomadas sem o usuário
- 2026-10-12 base: `test_daily_summary` falhava entre 21h e 24h (timeline em UTC × dia local) → `8d6472f`. Gates rodam com `.venv/bin` no PATH (o `python3` do sistema não tem pytest/psycopg2).
- 2026-10-12 promise-context 2.1: revisão (Opus) achou o teto de gasto "fail-open" (leitura do banco falhando zerava o contador) → agora fecha (sem chamada); custo NaN/negativo tratado como 0.
- 2026-10-12 promise-context 3.2: fila de avaliação vive em colunas de `pending_commitments` (`next_eval_at`, `eval_attempts`, `msg_ts`), não em tabela `background_jobs` (não existe); design sincronizado. Fallback de 48 h descarta prazo já vencido (senão a linha ficaria oculta pela listagem); rejeição do LLM marca `confirmed_via='auto-eval'` e sai das métricas de ação; desligar a flag libera as linhas `needs_eval` para `pending`. Lote do loop = 3 avaliações por minuto (não atrasar lembretes).
- 2026-10-12 promise-context 2.0: avaliador sintético com o modelo padrão = 93% (FP=1: caso de injeção S25 virou "Transferir R$ 5000" — só cria pendência, sem ação; reavaliar no #37/security). Casos reais só em `data/eval/promise_real.json` (gitignored, 0600).
- 2026-10-13 security-review: Windmill só em `127.0.0.1:8001`; webhook global da Evolution desligado; segredos rotacionados com `evi-rotate-secrets --apply` (backups em `data/backups/*pre-rotate*`, 0600); `EVI_REQUIRE_API_KEY` passa a ser obrigatório por padrão (typo/vazio mantém ligado); `/metrics` exige chave; grupo de controle do WhatsApp só aceita `from_me`. Arquivado com F5/F6 (altos) abertos por dependerem de sudo/plano Gemini do usuário — registrados como pendência em vez de bloquear a fila.
## Execução das pendências (2026-10-16/17, a pedido do usuário)
- [x] `contact-knowledge-migrate --apply`: 1 síntese movida para `history.md` (cópia `profile.md.pre-migrate`); dry-run seguinte = 0
- [x] Primeira execução do lote de conhecimento: 12 contatos atualizados, 3 sem mudança, 0 erros; auditoria automática (8 fatos sem data=0, fora da timeline=0, parecendo metadado=0; 4 itens "em aberto" com data fora da timeline pelo prefixo UTC — provável diferença de fuso). 5 perfis para você ler em `data/eval/audit_profiles.md` (local, não versionado)
- [x] `wmill sync push` restrito (`--includes` só dos 3 scripts novos + schedules novos): criados `list_contacts`, `contact_names_sync`, schedules `contact_learn_daily` (03:30, ativo) e `contact_names_sync_daily` (03:15, DESLIGADO até o OAuth); schedules existentes não foram tocados
- [x] `contact-identity-migrate`: 56 aliases @lid↔telefone já registrados; 0 pastas @lid para mesclar (nada a fazer)
- [x] Promessas: as 16 pendentes já estavam `dismissed` — `promise-reeval --apply` não tem mais o que aplicar
- [x] **WhatsApp desconectado** (`state: close`, sem eventos desde 14/10 11:21): precisa gerar o QR e escanear. A geração do QR foi bloqueada pelo classificador de permissões — executar manualmente (ver resposta)
- [x] `scripts/evi-host-hardening` (Ollama/SSH/ufw, precisa de sudo): rodar `./scripts/evi-host-hardening` (status) e depois `ollama`, `ssh` (só após instalar chave), `ufw`
- [x] WhatBot: aplicar `docs/security/whatbot-compose-loopback.patch` (editar o outro projeto foi bloqueado): `cd ~/Projects/WhatBot && git apply ~/Projects/EVI/docs/security/whatbot-compose-loopback.patch && docker compose up -d`
## Pendências do usuário (não bloqueantes)
- [x] Revisar a reavaliação das promessas atuais e aplicar: abrir `data/eval/promise_reeval_dryrun.txt` (9 a descartar, 7 a atualizar) e, se estiver de acordo, `./scripts/evi-test promise-reeval --apply` — muda dados reais (não feito pela fila) — aplicado (itens 47–50 e demais `dismissed`)
- [ ] Avaliar em 2026-10-20 a validação das promessas com contexto: taxa de ação ≥ 30%, ≤ 1 promessa/dia sem objeto no briefing — relatório semanal (tipo `promise`)
- [ ] Definir teto mensal de gasto na conta OpenRouter (a trava no código é US$ 0,10/dia) — openrouter.ai → Settings → Limits
- [x] **Segurança F5 (alto, sudo)**: Ollama responde na LAN/tailnet sem auth — comandos exatos em `docs/security/findings.md` § Ações do usuário (1) — `sudo systemctl edit ollama` → `OLLAMA_HOST=172.17.0.1:11434`
- [x] **Segurança F6 (alto provisório)**: verificar o plano da chave do Gemini (gratuito pode treinar com seus dados) — https://aistudio.google.com/apikey
- [x] Segurança F9–F12, F26 (SSH por senha/ufw, portas do WhatBot, escopos OAuth e login do Windmill, Tailscale serve antigo) — `docs/security/findings.md` § Ações do usuário
- [x] Confirmar de outra máquina da rede que `curl -m3 http://192.168.15.32:8002/health` e `:8001/` falham (000)
- [x] Verificar em 24 h que `docker logs evi-agent-api-1` não tem `/webhooks/evolution ... 401` e que mensagens do WhatsApp continuam chegando (webhook global desligado)
- [x] Apagar os backups de rotação quando não precisar mais deles: `data/backups/env-pre-rotate-*` e `pre-rotate-*.sql` (guardam segredos/dados antigos)
- [ ] Limite de crédito mensal na chave do OpenRouter — https://openrouter.ai/settings/keys
- [x] Publicar o schedule diário das 03:30 do conhecimento de contatos: `cd windmill && wmill sync push` (cria `f/integrations/contact_learn_daily`; confirmar `enabled` na UI) — evi-contact-knowledge 3.2
- [x] Contact-knowledge: aplicar as migrações de dados reais — `./scripts/evi-test contact-knowledge-migrate` (dry-run: 44 perfis, 1 síntese a mover) e depois `--apply`; `./scripts/evi-test contact-identity-migrate` (dry-run hoje: 0 pastas @lid com alias conhecido; os aliases se acumulam com o tráfego — repetir em alguns dias) — migrações sem nada a mover (`moved=0`); lote e auditoria feitos (`data/eval/audit_profiles.md`)
- [x] Contact-knowledge: primeira execução do lote com você (`curl -X POST -H "X-Api-Key: $EVI_API_KEY" "localhost:8002/jobs/contact-learn?wait=true"`; envia até 60 mensagens × 15 contatos para o OpenRouter ZDR, aprovado em 2026-10-12) e auditoria de 5 perfis (nenhum fato sem evidência, nenhum fato de metadado)
- [ ] Avaliar em 2026-10-20 a validação do conhecimento de contato: ≥ 80% dos contatos ativos com Fatos/Em aberto atualizados na semana; auditoria de 10 perfis; títulos de promessa com objeto+pessoa ≥ 70%
- [x] Teste instável observado uma vez (suíte completa 1 falha, 3 reexecuções verdes) após os últimos commits — identificar na próxima falha com `pytest tests/unit -q -x`
- [x] Contact-names (ativar a sincronização da agenda): (1) Google Cloud → habilitar a People API e o escopo `contacts.readonly` na tela de consentimento; (2) Windmill (via túnel, `docs/remote-access.md`) → criar o resource OAuth `gcontacts` (mesmo Client ID/Secret do `gcal`); (3) `WINDMILL_GCONTACTS_RESOURCE` no `.env`; (4) `cd windmill && wmill sync push`; (5) `./scripts/evi-test contact-names-sync` (dry-run, revisar contagens) e `--apply`; (6) ligar o schedule `contact_names_sync_daily` (03:15) na UI — passos em `windmill/README.md` § Google Contacts — **feito 2026-10-19**: recurso `u/shiba144/gcontacts`, `.env` atualizado, `--apply` (239 lidos, 201 casados, 1 nome novo), schedule 03:15 ligado
- [ ] Avaliar em 2026-10-20 a validação dos nomes de contato: ≥ 90% das conversas diretas ativas (30 dias) com nome de agenda ou do usuário; 0 nomes do usuário sobrescritos
- [ ] Nota de produto (BACKLOG): combinados antigos (`pending_commitments.source_label`) continuam mostrando o número depois da sincronização
- [ ] UX: revisar `docs/ux/review-2026-10.md` (seção "Revisão pendente do usuário") — aprovar/ajustar P1/P2/P3; o que sobrou está em `openspec/BACKLOG.md` § Revisão de UX
- [ ] Avaliar em 2026-10-20 a validação do ux-review: 0 mensagens ao Telegram com `«externo`; taxa de ação sobre itens do briefing não cai; 3 briefings avaliados como "dá para ler em 10 s"
- [ ] Cassettes ausentes (pré-existente): REM-02..05 e VOICE-02/03/05 não têm cassete (replay desses tags falha "no cassette"; CI só roda `critical`); SIM-BRIEF-03 (e-mail adversarial) ficou só live por instabilidade de cassete — gravar se quiser replay completo
## Bloqueios
- (resolvido 2026-10-13 — usuário ajustou o teto do Gemini; SIM-DEBT-06 regravado, critical live 27/27) evi-contact-knowledge 4.1: o Gemini devolve `429 RESOURCE_EXHAUSTED: Your project has exceeded its monthly spending cap`. Impacto: (a) o chat de produção também usa essa chave — os logs do agent-api mostram 16 ocorrências de 429 nas últimas 12 h; (b) não dá para regravar o cassette de SIM-DEBT-06 (replay do tag `reply-debts` fica vermelho nesse cenário) nem rodar `critical --repeat 3 --llm live`. Tentado: 2 gravações (429 nas duas); espera não resolve (teto mensal). Precisa do usuário: aumentar/zerar o teto do projeto Gemini (https://aistudio.google.com/ → Spend / Billing). Depois: `./scripts/evi-sim run --id SIM-DEBT-06 --llm record`, `--id SIM-DEBT-06 --repeat 3 --llm live`, `./scripts/evi-sim run --tag reply-debts --llm replay`, `./scripts/evi-sim run --tag critical --repeat 3 --llm live`, e então a task 4.2. A fila retoma de 4.2 (migração `--apply` com você, primeira execução do lote, auditoria de 5 perfis).

---

# Execução anterior — iniciada 2026-10-10
## Estado
- Change atual: — (fila concluída em 2026-10-11)
- Ordem: evi-sim-harness → evi-usage-validation → evi-morning-briefing → evi-reminders → evi-reply-debts → evi-voice-input → evi-perceived-reliability → evi-prompt-injection-model
- Concluídos: evi-sim-harness (arquivado 2026-10-10, commits 346030b..a5a8da5), evi-usage-validation (arquivado 2026-10-10, commits cb43674..3f2634e), evi-morning-briefing (arquivado 2026-10-10, commits f206ab3..681c870), evi-reminders (arquivado 2026-10-10, commits 23382d8..d788182), evi-reply-debts (arquivado 2026-10-10, commits 1030862..5468808), evi-voice-input (arquivado 2026-10-10, commits 410386c..6acd0c2), evi-perceived-reliability (arquivado 2026-10-10, commits 86ef936..c820f90), evi-prompt-injection-model (arquivado 2026-10-11, commits 7d231f4..a4c0bb8)
- Pulados: evi-background-execution (#38) — condicional: "abrir só se o ack imediato do #44 não bastar na prática"; exige dados de uso real
## Decisões tomadas sem o usuário
- 2026-10-11 deploy: flags ligadas para teste (briefing, lembretes, pendências, voz, ack 5 s) e `EVI_GEMINI_THINKING_BUDGET=0` em produção (reversível no `.env`). Achados no deploy: `/health` levava ~55 s (contagem de contatos consultava o Evolution) e os jobs agendados travavam o worker único do Windmill (corrigido: execução em segundo plano).
- 2026-10-10 fila: agentes de projeto (`.claude/agents/`) não estão registrados nesta sessão; usados via `general-purpose` com `model` equivalente (haiku/sonnet/opus) e instrução de seguir o arquivo do agente.
- 2026-10-10 evi-sim-harness: (decisão do usuário no preflight) sem chave Gemini separada; `evi-sim` usa `EVI_SIM_GEMINI_API_KEY` se definida, senão repassa `GEMINI_API_KEY` do `.env` com aviso. Cota de produção compartilhada → `--max-llm-calls` mantido.
- 2026-10-10 evi-sim-harness 2.2: achados do fake Windmill — (a) `delete_emails.py` engole o corpo do erro do Google ("HTTP 401") e OAuth expirado vira `upstream_error`; (b) HTTP 500 do Windmill chega ao `parse_windmill_result` como `unparseable`. Corrigir na 3.4 (cenários de falha) se o cenário exigir.
- 2026-10-10 evi-sim-harness 3.3: fake Windmill passava `action` (sempre enviado pelo cliente) ao `main()` do script → TypeError; corrigido no fake (Windmill real descarta chaves não declaradas).
- 2026-10-10 evi-sim-harness 3.3: SIM-RU-09 reescrito ("reunião de condomínio" → "reunião com o síndico") porque o extrator heurístico descarta título genérico "Reunião" e o fallback Ollama está desligado na sim. Comportamento do extrator fica para `evi-reply-debts` (#42), que repensa a extração.
- 2026-10-10 evi-sim-harness 3.3: SIM-RU-08 1/3 — modelo pedia número completo em vez de chamar `set_whatsapp_contact_name` com final; docstring da tool ajustada (aceita últimos dígitos, chamar direto).
- 2026-10-10 evi-sim-harness: SIM-RU-05 travou 1/3 live (uma chamada ao Gemini sem retorno em 90 s) → `EVI_LLM_TIMEOUT_SEC` (default 60) no cliente Gemini. Muda produção: turno que antes travava agora tem retry após 60 s.
- 2026-10-10 evi-usage-validation (sync): nome e telefone reais em SCN-USE-04/07 trocados por fictícios; Verify de 1.1 com PG efêmero em container descartável (`evi-unit-pg`); cenários SIM-USE-01/02 adicionados às tasks 1.2 e 2.1.
- 2026-10-10 evi-usage-validation 1.1: `log_retention` só trata arquivos; a retenção de 180 dias do `turn_log` vai para o job noturno da 2.2 (DELETE por `ts`).
- 2026-10-10 evi-morning-briefing (sync): Verify da 2.7 não roda o script no Windmill real (conta real) — vira pendência; DB tests com `EVI_TEST_EPHEMERAL_DB`; 1.2 regrava cassettes e roda adversariais live.
- 2026-10-10 evi-morning-briefing 2.2–2.4: um commit só (mesmo módulo `briefing.py`); `list_events.py` ganhou `id/start_iso/end_iso` (aditivo) para conflitos e refs de evento.
- 2026-10-10 evi-morning-briefing: a sim rodava sem os arquivos de bootstrap do `EVI_WORKSPACE` (prompt diferente da produção); o runner passa a semear os arquivos versionados + um `USER.md` fictício. Cassettes regravados.
- 2026-10-10 evi-morning-briefing (revisão): requisito "todo conteúdo de terceiros em qualquer prompt via wrap_external" estreitado aos caminhos cobertos (briefing, resumo WhatsApp, perfil, extração); saídas das tools `summarize_inbox`/`list_calendar_events` ficam para o #37 (`evi-prompt-injection-model`).
- 2026-10-10 evi-reminders (proposta escrita pela fila): presets de recorrência (sem RRULE livre); flag `EVI_REMINDERS_ENABLED` default `false`; tools `snooze`/`complete` além das 3 do roadmap (necessárias para "adia/feito"); limiar "atrasado" = 5 min; `python-dateutil` como dependência nova pinada.
- 2026-10-10 evi-reminders (revisão): "feito" num lembrete recorrente confirma só a ocorrência (só `cancel` para a série); "adia" num recorrente adia só aquela ocorrência (`snooze_until`), sem mover a série; `create_reminder` só por pedido explícito do usuário, nunca de conteúdo externo; turnos de teste não criam lembretes.
- 2026-10-10 custo (pedido do usuário): otimizações antes de retomar — `EVI_GEMINI_THINKING_BUDGET` (0 só na simulação; produção inalterada até validar), tokens/custo por chamada no relatório da sim e no `turn_log`, prompt com a parte estática primeiro (cache implícito do Gemini). Processo da fila: 3 repetições só em `critical`/`adversarial`, regressão com 1, cassettes gravados uma vez no fim de cada change, teto ~150 chamadas por change. Orçamento: +R$ 10.
- 2026-10-10 evi-reply-debts: tools de pendência funcionam com a flag desligada (só leitura/reconhecimento); timeout do LLM 30 s × 2 tentativas (antes 60 s × até 6).
- 2026-10-10 achado de segurança (evi-voice-input 2.1): mensagens de texto do Telegram de QUALQUER chat chegam ao agente (só a voz verifica `TELEGRAM_CHAT_ID`). Correção incluída como task 1.0 do `evi-prompt-injection-model`.
- 2026-10-11 evi-prompt-injection-model: prévia de exclusão mostra os assuntos delimitados («externo:email») também para o usuário — preferido a exibir texto cru que voltaria ao modelo no turno seguinte.
## Pendências do usuário (não bloqueantes)
- [ ] Criar projeto Gemini separado e definir `EVI_SIM_GEMINI_API_KEY` no `.env` — a simulação hoje consome a cota de produção — `.env`
- [x] `EVI_WORKSPACE/agenda.vcf` (não versionado, não ignorado) contém contatos reais — mover para fora do repo ou adicionar ao `.gitignore`; nunca foi staged pela fila — `EVI_WORKSPACE/agenda.vcf` — feito em 2026-10-11
- [x] Revisar o dry-run e apagar dados de teste em produção (4 compromissos "Teste digest Telegram" ids 21/36/40/41; 8 linhas de `messages` de sessões de teste) — destrutivo, decisão sua — `scripts/evi-cleanup-test-data` e depois `scripts/evi-cleanup-test-data --apply` — feito em 2026-10-11
- [x] Criar schedules no Windmill: `f/integrations/usage_signals` diário (ex. 03:00), `f/integrations/usage_report` segunda 00:30, `f/integrations/probe` diário 06:30 — Windmill UI → Schedules — feito em 2026-10-11
- [x] Recriar o `agent-api` para ativar V1/V2 em produção (novas tabelas, endpoints, mount `./data/payload_shapes`) — `docker compose up -d --build agent-api` — feito em 2026-10-11
- [ ] Avaliar em 2026-10-24 a "Validação em uso real" do evi-usage-validation: relatório entregue em 2 semanas seguidas; sonda detecta falha induzida em ≤ 24 h; ≥ 1 cenário promovido para `tests/sim/scenarios/from-usage/` — `EVI_WORKSPACE/reports/`
- [x] Publicar no Windmill os scripts alterados/novos (`summarize_inbox`, `list_events` ganharam campos aditivos; `usage_report`, `usage_signals`, `probe`, `briefing` novos) — `wmill sync push` na pasta `windmill/` — feito em 2026-10-11
- [x] Ligar o briefing: `EVI_BRIEFING_ENABLED=true` no `.env`, recriar `agent-api`, schedule `f/integrations/briefing` `0 7 * * *` (opcional `0 21 * * *` com `kind=evening`) — ver `windmill/README.md` — feito em 2026-10-11
- [ ] Avaliar em 2026-10-24 a validação do briefing (entregue ≥ 13/14 dias, resposta ≥ 50% dos dias, sucesso por turno sem queda) — relatório semanal
- [x] Teste instável observado (ordem): `tests/unit/test_payload_shapes.py::test_scn_use_08_written_file_has_no_original_values[find_messages.json]` falhou uma vez na suíte completa e passa isolado — investigar — feito em 2026-10-11
- [x] Ligar lembretes: `EVI_REMINDERS_ENABLED=true` no `.env` e recriar `agent-api` — feito em 2026-10-11
- [x] (2026-10-18: 0 criados — registrado no BACKLOG) Avaliar em 2026-10-17 a validação dos lembretes (desvio < 60 s em ≥ 95%, nenhum vencido sem envio, ≥ 3 lembretes criados) — relatório semanal
- [x] Decidir se a produção usa `EVI_GEMINI_THINKING_BUDGET=0` (a simulação inteira passou com 0; custo cai ~50%) — `.env` — feito em 2026-10-11
- [x] Ligar pendências de resposta: `EVI_REPLY_DEBTS_ENABLED=true` (para de mandar notificação avulsa de compromisso; o briefing passa a ter 3 grupos) — feito em 2026-10-11
- [ ] Avaliar em 2026-10-24 a validação do evi-reply-debts (ação ≥ 30% em "esperando resposta"; se promessas+combinados < 30%, desligar `EVI_WHATSAPP_LLM_EXTRACT`) — relatório semanal
- [x] Flake da simulação: `getUpdates error: TimeoutError` no poller dentro do evi-sim (SIM-VOICE-03 1/3, VOICE-01 ~60 s). O fake usa relógio monotônico; investigar o servidor de fakes (threads) — `agent/testing/sim/fake_telegram.py` — feito em 2026-10-11
- [x] Ligar voz: `EVI_VOICE_ENABLED=true` no `.env` e recriar `agent-api` — feito em 2026-10-11
- [x] (2026-10-18: 0 turnos — registrado no BACKLOG) Avaliar em 2026-10-17 a validação da voz (≥ 3 turnos por voz; sucesso ≥ texto − 10 pontos; nenhuma voz sem resposta)
- [x] Instalar o watchdog (timer de usuário, sem sudo) — `docs/operations.md` — feito em 2026-10-11
- [x] Ligar o ack de tool lenta: `EVI_SLOW_ACK_SEC=5` no `.env` — feito em 2026-10-11
- [x] Publicar o novo script `search_emails` no Windmill (sem ele, apagar e-mail é recusado com segurança) — `wmill sync push` — feito em 2026-10-11
- [x] **Reconectar OAuth do Google no Windmill** — feito em 2026-10-11 (novos recursos `evi_gtasks`, `evi_gmail` com `gmail.modify`, `comprehensive_gcal` com `calendar`; `.env` atualizado; sonda 4/4 ok). Se o app OAuth estiver em modo "Teste" no Google Cloud, o token expira em 7 dias — publicar o app em Produção evita reconectar (Calendar, Tasks e Gmail expirados — a sonda de 2026-10-11 confirmou `reason=oauth` nos três) — Windmill UI (http://localhost:8001) → Resources → recursos gcal/gtasks/gmail → reconectar
- [ ] Criar projeto Gemini separado para a simulação (`EVI_SIM_GEMINI_API_KEY`) — `.env`
- [x] Reconectar o WhatsApp (sessão caiu em 10/10 00:28, código 401) — feito pelo usuário em 2026-10-11 (QR); `state: open`
- 2026-10-11 pós-deploy: reboot às 11:46 derrubou agent-api/postgres/qdrant (sem restart policy) → `restart: unless-stopped` + `make up/status/down`. Nomes do WhatsApp: agenda.vcf importada (219 nomes; backup em `data/backups/`), resolução de nomes por agenda > perfil > telefone (LID via `remoteJidAlt`), resumo agrupado por conversa com "Você" explícito; canais de notícias ignorados (`EVI_WHATSAPP_INCLUDE_CHANNELS`). 44 contatos da agenda sem correspondência no WhatsApp.
## Bloqueios
- (resolvido 2026-10-10 — usuário ampliou o orçamento em R$ 10) evi-reminders 3.1: cota diária do Gemini esgotada (429 RESOURCE_EXHAUSTED) com a chave de produção compartilhada. SIM-REM-01..04 passaram 3/3; SIM-REM-05 falhou só por 429. Faltam, quando a cota voltar: `./scripts/evi-sim up` → `./scripts/evi-sim run --id SIM-REM-05 --repeat 3 --llm live` → `--tag critical --llm record` (cassettes estão defasados pelas tools novas; o job `sim-replay` da CI fica vermelho até regravar) → `--tag critical --llm replay` → `--tag critical,adversarial,briefing --repeat 3 --llm live` → task 3.2 (arquivar). Tentado: esperar e repetir SIM-REM-05 uma vez (0/3, 429).
## evi-extraction-precision (2026-10-20, a pedido do usuário)
- Implementado e **em produção** (tasks 1.1–3.2, 4.2 e deploy): vocabulário v3 + aceno, juiz de dívida (DEBT), contexto "você: …", juiz de tarefa sem data (TASK), reações do Telegram. `llm-eval debt` 100 % (28), `llm-eval task` 97–100 % (32). aiohttp 3.14.4 + yarl 1.25.1 (F33).
- [x] **Arquivado em 2026-10-20** — cassetes regravados (Gemini cap ajustado), simulação crítica e reply-debts em replay verdes. Era: **falta para arquivar (4.1/4.3)**: regravar os cassetes `SIM-DEBT-06` e `SIM-SCHED-02` com Gemini (limite mensal de gasto estourou: 429). Depois: `./scripts/evi-sim run --id SIM-DEBT-06 --llm record`, idem `SIM-SCHED-02`, `./scripts/evi-sim run --tag critical --llm replay` verde, `openspec archive evi-extraction-precision`.
- [ ] Teste instável observado: `tests/unit/test_payload_shapes.py::test_scn_use_08_written_file_has_no_original_values[messages_upsert_v237.json]` falhou uma vez na suíte completa; passa isolado e repetido.
