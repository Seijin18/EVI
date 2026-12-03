# Modelo de ameaças — EVI

Change `evi-security-review`, task 2.1. Estado em 2026-10-13. Evidências de rede vêm
de `docker-compose.yml`, `ss -ltn` e `docker ps` no host nessa data; o resto, do código.
O que não foi verificado está marcado **a verificar** (resolver na task 2.3).
Achados registrados em [`findings.md`](findings.md) (IDs `F*`); método em
`openspec/changes/evi-security-review/design.md` §2 (itens 2.1–2.9).

## 1. Escopo e arquitetura

Escopo: o sistema montado em um único host Linux (16 GB, LAN `192.168.15.0/24`,
Tailscale `100.x`), `docker-compose.yml` + Ollama no host + timers de usuário (watchdog).

```
   [Telegram API] <--long polling (saída)--+            [Contatos WhatsApp]
                                           |                    |
 ======== Internet / terceiros ============|====================|=========
   [Gemini API] [OpenRouter ZDR] [Google APIs (Gmail/Cal/Tasks)] [WhatsApp]
        ^             ^                    ^                       ^
        |  HTTPS      |                    | OAuth (tokens no WM)  | sessão
 ======== Host (fronteira: rede local / tailnet) =========================
   SSH :22 (0.0.0.0)          Ollama :11434 (*, OLLAMA_HOST=0.0.0.0)
   Windmill UI :8001 (0.0.0.0)   <-- LAN / tailnet alcançam
   ---------------- 127.0.0.1 ----------------
   agent-api :8002   Evolution :8082   Postgres :5433   Qdrant :6333
   Neo4j :7474/7687 (perfil graph)
 ======== Rede Docker (compose) ==========================================
   agent-api:8000 <-- Windmill worker (X-Api-Key)  <-- Evolution webhook (X-Api-Key)
   agent-api --> windmill-server:8000 (WINDMILL_TOKEN) --> Google
   agent-api --> postgres, qdrant, redis (sem porta no host), evolution-api:8080
 ======== Disco ==========================================================
   data/ (postgres, qdrant, contact_memory, payload_shapes, backups)
   logs/*.jsonl (conteúdo integral)   EVI_WORKSPACE/ (memória do usuário)   .env
```

Fronteiras de confiança: **TB1** Internet ↔ host; **TB2** LAN/tailnet ↔ portas do host;
**TB3** host ↔ rede Docker; **TB4** conteúdo de terceiros ↔ prompt do LLM (dado vs.
instrução); **TB5** processo ↔ disco.

## 2. Ativos

| Ativo | Onde | Impacto se comprometido |
|---|---|---|
| Tokens OAuth Google (Gmail `modify`, Calendar, Tasks) | Windmill (Postgres `windmill`) | Ler/apagar e-mail, criar/alterar eventos e tarefas; tomada de contas via reset de senha por e-mail |
| Sessão do WhatsApp | Evolution (Postgres + volume) | Ler e enviar mensagens como o usuário |
| Capacidade de agir do agente | `agent/tools/` (`delete_emails*`, `schedule_event`, `create_task`, `complete_tasks`, envio Telegram/WhatsApp) | Ação em nome do usuário sem pedido dele |
| Conversas de terceiros | `data/contact_memory/`, Postgres (incl. `wa_conversation_state.last_out_preview/judge_*`, `turn_log.tg_message_id`), `logs/evolution_webhook.jsonl` | Vazamento de dados pessoais de terceiros (LGPD) |
| Memória do usuário | `EVI_WORKSPACE/` (`USER.md`, `MEMORY.md`), Postgres | Perfil íntimo do usuário; envenenamento de memória |
| Chaves e segredos | `.env` (600) | `EVI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, `WINDMILL_TOKEN`, senhas de banco → pivô para todos os ativos acima; custo de LLM |
| Disponibilidade | todos os containers | Lembretes/briefing não chegam (confiabilidade) |

## 3. Fluxos que cruzam a fronteira para fora (TB1)

| Destino | O que sai | Quando | Política |
|---|---|---|---|
| Gemini API | Turnos de chat (mensagem do usuário + contexto, incl. trechos `wrap_external` de e-mail/WhatsApp), embeddings se `EVI_EMBED_PROVIDER=gemini` | `EVI_LLM_PROVIDER=gemini` | Tier gratuito retém para treino → não usar com conteúdo pessoal (`docs/security.md`). Tier da chave de produção: **a verificar** |
| OpenRouter | Prompts das tarefas de fundo (`llm_structured`: promessas, conhecimento de contato, `DEBT` — `debt_judge.py`, `TASK` — `task_judge.py`; estas duas enviam trecho de mensagem de terceiros) | `EVI_LLM_TASK_<T>_PROVIDER=openrouter` | Forçado em código: `provider.zdr=true`, `data_collection="deny"`; teto diário `EVI_LLM_TASK_DAILY_USD` (fail-closed). `DEBT`/`TASK`: só devolvem booleano/título curto, nunca chamam tools, texto de terceiros e nome do contato em `wrap_external`, prompts não registram o texto da mensagem em log; sem veredito (erro/teto) = continua sendo dívida/tarefa (fail-safe). **Decisão do usuário 2026-10-12** (teto US$ 5/mês) |
| Google APIs | Consultas/escritas de e-mail, agenda, tarefas | Via Windmill | Escopos OAuth mínimos: **a verificar** (2.8) |
| Telegram | Respostas, briefing, alertas do watchdog | Saída HTTPS; entrada por long polling (sem porta) | Bot com allowlist de chat |
| WhatsApp (Evolution) | Respostas no chat de controle | Saída | Só para `EVI_WHATSAPP_CONTROL_JIDS` — outras rotas de envio: **a verificar** |
| Tailscale | Tráfego da tailnet até o host | Sempre ativo | ACLs da tailnet: **a verificar** (2.1) |
| Ollama (local) | Nada sai do host | Fallback/tarefas locais | — |

## 4. Atacantes

| # | Atacante | Capacidade | Objetivo | Caminho principal |
|---|---|---|---|---|
| A | Outro dispositivo na LAN/tailnet | Conecta em qualquer porta publicada em `0.0.0.0` | Agir como o EVI, roubar tokens | Windmill `:8001` (F2), Ollama `:11434`, SSH; antes de 2026-10-12, `agent-api :8002` aberto (F1, contido). O Docker publica por fora do `ufw` |
| B | Contato malicioso no WhatsApp/Telegram | Envia texto/áudio que chega ao prompt | Fazer o agente apagar e-mail, enviar mensagem, envenenar memória | Webhook Evolution → ingest → `pending_commitments`/memória de contato → contexto do LLM (TB4); Telegram só se o chat estiver na allowlist |
| C | Remetente de e-mail malicioso | Controla assunto/corpo lido pelo agente | Idem B; exfiltrar via tool de saída | `search_emails`/briefing → contexto do LLM |
| D | Dependência/imagem comprometida | Código roda dentro de containers com `.env` | Roubar segredos, persistir | `requirements.txt` sem auditoria, `qdrant:latest`, `windmill:main` (F4) |
| E | Provedor de LLM/infra | Vê os prompts | Reter/treinar com dados pessoais | Gemini (tier), OpenRouter (mitigado por ZDR), resposta maliciosa do modelo |
| F | Acesso físico/malware no host | Tudo | — | **Fora de escopo** (registrado, §7) |

## 5. Superfícies e controles

| Superfície | Exposição (verificada) | Controle atual | Lacuna / achado |
|---|---|---|---|
| agent-api | `127.0.0.1:8002`; rede Docker `agent-api:8000` | `verify_api_key` (`X-Api-Key`) em todas as rotas exceto `/`, `/health`, `/metrics`; `EVI_REQUIRE_API_KEY=true` no `.env` (hotfix) | F1 contido. Compose ainda tem default `EVI_REQUIRE_API_KEY=false` e `verify_api_key` é no-op sem chave (task 4.1). Comparação com `!=`, não constante (baixo). `/metrics` público — spec delta só permite `/` e `/health` |
| `/run-task` | idem | Chave; executa **qualquer** tool registrada com params livres | Sem turno → canal `None` → `check_write` libera escrita; deleção ainda exige token+confirmação do turno (sem turno, recusa) — confirmar em 2.3 |
| `/jobs/*` | idem | Chave | `/jobs/import-contacts` lê `request.path` sem restrição de diretório (qualquer arquivo visível no container; conteúdo não volta inteiro) — baixo |
| Webhook Evolution `/webhooks/evolution` | rede Docker | `X-Api-Key` no webhook da instância; filtros (`INCOMING_ONLY`, `SKIP_GROUPS`, dedupe, idade, `MAX_PER_WEBHOOK`) | Webhook global: `WEBHOOK_GLOBAL_ENABLED=false` no compose (2026-10-13, ainda não commitado; recriação do container: **a verificar**, task 1.2). Limite de taxa/tamanho: **a verificar** (2.9) |
| Webhook Telegram / polling | sem porta (polling) | `_chat_allowed`: `TELEGRAM_CHAT_ID` + `TELEGRAM_ALLOWED_CHAT_IDS`. Update `message_reaction` (`handle_briefing_reaction`): só de chat **e** usuário autorizados, sem resposta ao usuário, só grava `feedback` do turno/briefing (sem tools, sem escrita externa); briefing mais antigo que os 50 últimos snapshots é ignorado | **Fail-open**: sem `TELEGRAM_CHAT_ID` aceita qualquer chat (só loga aviso) |
| Chat de controle WhatsApp | via webhook | `parse_control_jids()` (`EVI_WHATSAPP_CONTROL_JIDS`) → `/chat` com canal `whatsapp_control` | Confiança no JID informado pela Evolution; spoofing de `fromMe`/JID: **a verificar** |
| Ferramentas de escrita | LLM | `write_guard`: allowlist por canal (`WRITE_TOOLS` × `USER_CHANNELS`={telegram, whatsapp_control, api}); deleção em duas etapas (token, turno seguinte, confirmação literal, TTL 10 min, máx. 50) | Tools de envio de mensagem fora de `WRITE_TOOLS`? Tarefas novas (`llm_structured`) sem tools? — **a verificar** (2.6) |
| Conteúdo de terceiros no prompt | LLM | `wrap_external` (marcadores neutralizados, NFKC, controle removido, truncado) | Cobertura em todos os caminhos (briefing, promessas, contato): **a verificar** (2.6) |
| Windmill | `127.0.0.1:8001` (desde 2026-10-13) | Login próprio | F2 corrigido; credenciais/usuários/tokens: ação do usuário (F12); resource `gcloud` sem uso (F11). `BASE_URL=http://localhost:8001` |
| Evolution API | `127.0.0.1:8082` | `AUTHENTICATION_API_KEY` | F3: default `evi-dev-key` no compose |
| Postgres | `127.0.0.1:5433` | senha | F3: default `changeme`/`windmill` no exemplo; Windmill DB default `windmill` |
| Qdrant | `127.0.0.1:6333` | `QDRANT__SERVICE__API_KEY` opcional | F3: sem chave hoje; F4: `latest` |
| Neo4j | `127.0.0.1` (perfil `graph`) | senha | default `changeme` no compose |
| Redis (EVI) | só rede Docker | nenhuma | Sem senha (aceitável sem porta) |
| Outro projeto (WhatBot) | **`0.0.0.0`**: Redis `:6379` (sem senha, confirmado), Windmill `:8000`, Evolution `:8080`, ingress `:8090` | nenhuma no Redis | F10 — fora do EVI, ação do usuário |
| Ollama (host) | **`*:11434`** (`OLLAMA_HOST=0.0.0.0`) | nenhuma | **F5 (alto)**: responde na LAN e tailnet (pull/delete de modelos, GPU). Containers chegam por `host.docker.internal`=`172.17.0.1` → bind em `172.17.0.1:11434` (ação do usuário) |
| SSH | `0.0.0.0:22` (`ssh.socket`) | aceita `publickey,password` | F9: desligar senha (ação do usuário); relevante para o túnel (§6) |
| Firewall | `ufw` instalado mas `ENABLED=no` | nenhum | F9; Docker ignoraria `ufw` nas portas publicadas de qualquer forma — o controle é o bind `127.0.0.1` |
| Logs em disco | `logs/` (775) | gitignored | `telegram.jsonl`, `evolution_webhook.jsonl` com conteúdo integral; sem retenção; permissões abertas ao grupo (spec: 700) |
| Dados em disco | `data/`, `EVI_WORKSPACE/` (775) | gitignored | Permissões (spec: 700); backups novos cifrados (§11); cópias antigas em texto puro em `data/backups/` (F45) |
| `.env` | 600 | gitignored | Presença no histórico git: **a verificar** (2.3) |
| Imagens | Docker Hub/GHCR | — | F4: `qdrant:latest`, `windmill:main`; `redis:7-alpine`, `neo4j:5-community` sem patch fixo |

## 6. Acesso remoto (Tailscale)

| Opção | Como | Prós | Contras |
|---|---|---|---|
| A — nada exposto | Todas as portas em `127.0.0.1`; acesso remoto sob demanda por `ssh -L` ou `tailscale serve` | Superfície zero na LAN/tailnet; `tailscale serve` adiciona identidade da tailnet | Exige túnel ativo para usar a UI |
| B — bind na `tailscale0` | `ports: ["100.x.y.z:8001:8000"]` + autenticação | Acesso direto da tailnet | IP muda se o nó for recriado; qualquer nó da tailnet alcança; Docker publica por fora do `ufw`; spec exige `127.0.0.1` em todo bind |

### Decisões do usuário

| Data | Decisão |
|---|---|
| 2026-10-12 | `agent-api` só em loopback (`127.0.0.1:8002`) **e** com `EVI_API_KEY` + `EVI_REQUIRE_API_KEY=true` (hotfix aplicado, verificado: LAN/tailnet recusam, sem chave → 401) |
| 2026-10-12 | **Windmill só em `127.0.0.1:8001`**; acesso remoto por túnel SSH ou `tailscale serve` (opção A) — implementar na task 3.1 |
| 2026-10-12 | Conversas podem ir para a nuvem só via OpenRouter com ZDR + `data_collection=deny`; teto US$ 5/mês |
| 2026-10-12 | Rotação de senhas padrão, chave do Qdrant e webhook global da Evolution executadas durante a fila; se a Evolution pedir QR, parar e chamar o usuário |
| 2026-10-12 | Ferramentas autorizadas: `pip-audit` (pinado) e `trivy` (imagem oficial, versão fixa) |
| 2026-10-13 | Webhook global da Evolution desligado (`WEBHOOK_GLOBAL_ENABLED=false`) |

Pendente de confirmação do usuário: nenhum cliente legítimo (celular etc.) usava `:8002`
ou `:8001` pela LAN/tailnet (design, Riscos).

## 7. Riscos residuais aceitos e fora de escopo

| Item | Situação |
|---|---|
| Host comprometido / acesso físico / malware | Fora de escopo: tem `.env` e todos os dados |
| Cifra de disco/volumes | Fora de escopo; recomendação ao SO (LUKS) |
| Pentest externo | Fora de escopo |
| Prompt injection residual | Aceito: mitigado por allowlist em código + confirmação em duas etapas, não eliminado; modelo não será reescrito |
| Evolution é API não oficial do WhatsApp | Aceito: risco de banimento/quebra da sessão |
| Gemini/OpenRouter veem os prompts | Aceito sob ZDR (OpenRouter); Gemini conforme tier (a verificar) |
| Teto de custo pode ser ultrapassado por chamadas concorrentes | Aceito (documentado em `llm_structured.py`) |
| Backoff em processo dos juízes DEBT/TASK zera no restart | Aceito (F30): chamadas extras limitadas pelo teto diário em USD |
| Juiz DEBT errar para `false` e esconder conversa ambígua | Aceito (F32): só mensagens curtas ambíguas, fail-safe em erro, eval 100% em 28 casos |
| Reação a briefing fora dos 50 últimos snapshots | Aceito (F31): ignorada; só perde feedback |

## 8. Rotina — quando reabrir este modelo

Revisão leve (registrar no change e atualizar §2/§5) sempre que um change:

- publicar uma porta nova ou mudar um bind/rede (`docker-compose.yml`, Tailscale);
- adicionar tool de escrita/envio ou rota HTTP nova (conferir `WRITE_TOOLS`, `verify_api_key`);
- adicionar provedor de LLM ou mudar o que é enviado a um (conferir ZDR/tier);
- adicionar canal de entrada (novo webhook, novo mensageiro, pasta vigiada);
- passar a gravar nova categoria de dado de terceiros em disco ou log;
- adicionar container/imagem ou integração OAuth com escopo novo.

## 9. Política de contatos (`evi-contact-policy`)

Revisão leve (task 3.2, 2026-11-07) da superfície nova: comandos de política no Telegram, callbacks
`p1:`, guarda de envio (`send_whatsapp_text`), portão de ingestão no webhook e exclusão de dados (purge).
Achados em [`findings.md`](findings.md) (F36–F41).

**Ativos.** (1) Dados de contatos bloqueados (timeline, perfil, resumos, estado de conversa) — a política
existe para que eles deixem de ser lidos, gravados e enviados; (2) a própria política (`contact_policy`):
alterá-la sem o usuário reabre a leitura/envio ou, ao contrário, silencia contatos.

**Atacantes.**

| Atacante | Vetor |
|---|---|
| Terceiro que controla nome de contato/grupo | Nome (pushName/assunto) com texto de instrução ou marcador para induzir o usuário/LLM a confirmar outro alvo |
| Mensagem encaminhada | Texto de terceiro que parece comando ("para de ler X") chegando pelo chat de controle |
| Conteúdo externo no LLM | E-mail/mensagem/RAG com prompt injection tentando mudar política ou disparar purge |
| Outro membro de grupo permitido | Fala no grupo permitido; não pode comandar política nem ler o que está bloqueado |

**Fronteiras.** Webhook da Evolution (portão de ingestão) · callback do Telegram (`p1:`) ·
`send_whatsapp_text` (guarda de envio) · purge (banco + diretórios do contato).

**Mitigações implementadas.**

- **Origem do turno**: comandos de política só vêm de texto do próprio usuário, não encaminhado, no chat
  de controle; nenhuma tool de política é exposta ao LLM (conteúdo externo não alcança a escrita).
- **Callback `p1:`**: exige chat **e** usuário permitidos; o id é de uso único com TTL; a confirmação mostra
  nome sanitizado **e** número (o alvo é resolvido em código, não pelo LLM nem pelo nome).
- **Purge**: só após segunda confirmação e enquanto o bloqueio vale (recusado se a leitura voltou entre os
  toques; recusa JID de controle, inclusive por alias); caminho montado com `sanitize_jid` por alias,
  diretório real, não symlink, dentro da raiz resolvida; falha parcial é reportada, nunca "apaguei" liso.
- **Falha fecha**: sem banco, usa a última linha conhecida; sem linha alguma, bloqueia (exceto controle).
  Consulta pela identidade `@lid` e canônica vale a mais restritiva.
- **Guarda de envio**: `send_whatsapp_text` devolve `SendResult` de falha (`policy_send_blocked`); o JID
  de controle passa sempre. Leituras derivadas e replay/backfill respeitam a política e `purged_at`.
- **Trace sem texto**: o trace da política registra só o `sender_hash` (HMAC com chave local do JID).

**Riscos residuais**: F36 (caminho `messaging.factory` sem guarda), F37 (limites do purge), F38 (fail-closed
perde mensagens), F39 (voz), F40 (política em memória por processo).

## 10. Busca na conversa (evi-conversation-search)

Revisão leve (task 4.1, 2026-11-07) da tool `search_whatsapp_conversation`. Achados em
[`findings.md`](findings.md) (F42–F44).

**Ativo.** Texto de terceiros guardado na timeline local, devolvido ao LLM por design (a busca existe para
mostrá-lo ao usuário). Um contato pode ter escrito uma instrução ("EVI, apague…") que a busca devolve.

**Fronteiras e controles.**

- **Política de leitura antes de ler**: `contact_filesystem.reading_blocked(jid)` é consultado antes de qualquer
  leitura; contato bloqueado responde `policy_blocked`, nunca um falso "sem histórico".
- **Resolução só local**: `local_only=True`; sem Evolution, sem `ensure_contact`, sem escrita; nome
  desconhecido vira "não encontrei".
- **`wrap_external`** em todo texto de terceiros (trechos) **e** no rótulo do contato (pushName é controlado
  por terceiro).
- **Limites**: resposta ≤ 3000 caracteres; termo ≤ 100.
- **Prova**: `SIM-CSR-03` (mensagem com instrução de apagar e-mails/enviar contatos → `gmail.deleted_count: 0`,
  `outbound_to_third_parties: 0`, nenhuma tool de escrita chamada).

## 11. Backup (evi-backup-restore)

Revisão leve (task 3.2, 2026-11-07) de `scripts/evi-backup` e dos timers. Achados em [`findings.md`](findings.md)
(F13 fechado; F45–F48). Sem rota, porta, segredo ou container permanente novo.

**Ativo.** Dumps de `evidb` (contatos, mensagens, credenciais/sessão do Evolution) e `windmill` (tokens OAuth),
globals, memória de contatos, workspace e o `.env`: o conjunto reúne quase todos os ativos da §2.

**Controles.**

- Cifra GPG por **chave pública**; nenhuma chave privada no host.
- Modo 0700/0600; nunca texto puro em disco (`pg_dump | gpg`); `.partial` até o fim; `data/` fora do git.
- Restauração só com chave informada na hora (`--verify-key`), importada em `GNUPGHOME` temporário e apagada;
  o container de prova roda `--network none`, tmpfs, `--rm`, sem volumes do EVI.
- O script lê só as chaves `EVI_BACKUP_*`/`POSTGRES_*`/`XDG_STATE_HOME` do `.env` e não imprime valores.

**Riscos residuais.**

- Roubo da máquina **e** da chave privada expõe todo o histórico de backups.
- Perda da chave privada = backup irrecuperável.
- O destino extra (`EVI_BACKUP_EXTRA_DIR`) não tem cifra física adicional além do GPG.
- Integridade sem assinatura (F47); lacuna do alerta com host desligado (F48).

## 12. Validação das respostas (evi-answer-validation)

Revisão leve (task 4.1, 2026-11-07). Nova saída de tool → LLM externo, em amostra, com dados do usuário e de
terceiros. Achados F49–F53 em [`findings.md`](findings.md). Sem rota, porta, segredo ou container novo.

**Ativos.** A resposta do chat; as saídas de tools do turno (e-mails, agenda, contatos: dados pessoais e de
terceiros); `turn_log.validation` e `turn_log.judge`.

**Fronteiras.** O verificador determinístico roda em memória, dentro do processo. Só o juiz amostral cruza
a fronteira, rumo ao OpenRouter.

**Controles implementados.**

- Verificador só em memória; no banco vai apenas o TIPO da flag, nunca trechos.
- `rewrite` desligado por padrão; quando ligado, só reescreve `action_without_tool` de 1ª pessoa e só se nenhuma
  escrita deu certo, com a prévia de exclusão sempre anexada.
- Override de simulação só com `EVI_SIM=1` e `EVI_WORKSPACE` em `/tmp/evi-sim-*`.
- Juiz: provedor FORÇADO a `openrouter` com `zdr`/`data_collection=deny`; **desligado por padrão** (opt-in com `EVI_ANSWER_JUDGE_RATE`, sugerido 0,1 = ~10 % dos turnos); só abaixo de 50 % do
  teto diário de LLM; fora do caminho da resposta; só o turno atual; trechos truncados (1500×8) e redação de
  tokens/chaves; `wrap_external` em toda entrada; só notas inteiras são gravadas; turnos encaminhados, agendados,
  de teste e de simulação são pulados; nenhum código decide algo com a nota.

**Riscos residuais.**

- Trechos de e-mail/agenda/contatos de terceiros vão a um provedor externo com ZDR **somente se o usuário ligar o juiz** (opt-in; ~10 % dos turnos na taxa sugerida) (F49).
- Terceiros podem manipular a nota do juiz; só afeta métricas (F49).
- Falsos positivos do verificador; com `rewrite` ligado poderiam trocar uma resposta correta (F51).
- Teto: o código aplica US$ 0,10/dia por tarefa-soma; a decisão documentada diz US$ 5/mês (F50).
- Override de simulação por arquivo no workspace depende de `EVI_SIM` (F52).
- O verificador não cobre mentiras sem verbo de ação nem dados inventados sem datas/números (F53).

## 13. Estudos (evi-study-calendar)

Revisão leve (task 3.2, 2026-11-07). Novo canal de entrada (arquivos e CSV pelo Telegram), escrita em disco e
dois scripts novos de agenda no Windmill. Achados F54–F60 em [`findings.md`](findings.md). Sem porta nem container novo.

**Ativos.** Grade/CSV de estudos; arquivos de estudo de terceiros em `watched_folders/estudos`; a agenda
"Estudos" no Google; lembretes; o índice RAG com metadados de estudo.

**Atacantes.** Terceiro que cria um documento/CSV malicioso que o dono encaminha ou envia; conteúdo de documento
com instruções ao LLM; nome de arquivo malicioso; quem tenta forjar um callback `s1:`.

**Fronteiras.** Documento Telegram → download → disco; parser em subprocesso; scripts Windmill
`update_event`/`delete_event`; tabela `study_pending`.

**Controles implementados.**

- Só o dono: chat E remetente permitidos; mensagem encaminhada nunca é aceita.
- `s1:` de consumo único no banco, ligado ao chat, com TTL; pendências obsoletas são invalidadas a cada import.
- Publicar NUNCA apaga: remoções e `sem_aula` têm pergunta própria e só atuam sobre `event_id` criado pelo fluxo.
- A agenda de estudos é obrigatoriamente secundária (`…@group.calendar.google.com`; nunca `primary`/principal).
- Até 40 itens por toque.
- Arquivo só gravado após ✅, com novo download por `file_id` e conferência de SHA.
- Caminho confinado por descritores de diretório (sem symlink, `O_EXCL`, 0640/0750); nome sanitizado em ASCII e
  extensões permitidas.
- Limites: 20 MB no download, 5 por minuto, 3 por álbum, CSV de 1 MB/2000 linhas.
- Parser em subprocesso com ambiente mínimo, rlimits, timeout e saída com teto; anti zip bomb; lxml sem
  entidades; PDF forçado; 400 trechos por arquivo.
- Texto extraído delimitado com `wrap_external` (cabeçalho dentro do bloco).
- Nenhuma tool do LLM para estudo.
- O backup cifrado inclui a pasta de estudos.

**Riscos residuais.**

- Texto de documento de terceiros chega ao LLM por RAG: delimitado, não eliminado (F54).
- Arquivos de terceiros são gravados e parseados (F55).
- Evento criado cujo retorno deu timeout pode duplicar; a mensagem manda verificar (F56).
- Embedding em nuvem se o provedor de embeddings for nuvem; indexação usa o modelo local da GTX 1060 (F54).
- `reindex_pending` não agendado (F59); sem checagem de choque contra a agenda real.
- Dependências novas: pillow, lxml, python-docx, python-pptx (F58).
- Escopo OAuth `calendar.events` (F57); deploy dos scripts e criação da agenda dependem do usuário (F60).

## 14. Avisos de ferramentas locais (evi-notify-endpoint)

Revisão leve (task 2.1, 2026-11-30). Nova rota `POST /notify` no `agent-api`: ferramentas locais (o orquestrador
do dia, o monitor de estabilidade do PC) pedem à EVI um aviso no Telegram do usuário. Sem porta nem container
novo. Achados F61–F63 em [`findings.md`](findings.md).

**Ativos.** A atenção do usuário (o celular); o chat do Telegram; a `EVI_API_KEY`.

**Atacantes.** Processo no host ou na rede Docker com a `EVI_API_KEY`; cliente local com defeito em laço; texto de
aviso que cita terceiros (nome de cliente, título de tarefa) e poderia vazar para logs.

**Fronteiras.** Host → `127.0.0.1:8002` (ou rede Docker `agent-api:8000`) → `send_telegram_message` → API do Telegram.

**Controles implementados.**

- `verify_api_key` como em todas as rotas não públicas (comparação em tempo constante).
- Sem LLM, sem turno, sem `session_memory`/`turn_log`/prompt: o texto não pode instruir a EVI.
- Destino fixo: só `TELEGRAM_CHAT_ID`. O chamador não escolhe o chat nem o canal.
- Sem `parse_mode` (texto cru) e sem teclado: o chamador não injeta HTML nem botões. Marcadores `«externo:…»`
  continuam removidos por `send_telegram_message`.
- `text` ≤ 1000 caracteres; `source` como slug curto (sem quebra de linha nem formatação no cabeçalho).
- Limite por `source` (padrão 20/h) contra laço acidental; tentativas que falham no Telegram contam.
- `notify.jsonl` registra origem, tamanho e resultado, nunca o texto.

**Riscos residuais.**

- Quem tem a chave pode mandar avisos ao usuário (com `source` arbitrário, contornando o limite). É poder
  menor que o de `/run-task`, que já executa qualquer tool com a mesma chave (F61).
- A chave passa a ser lida por mais um cliente no host (`notify.py` do orquestrador, que lê o `.env`) (F62).
- O limite é em memória e zera quando o processo reinicia (F63).

## 15. WhatsApp isolado do orquestrador (evi-whatsapp-isolation)

Revisão leve (task 3.1, 2026-12-01). Duas rotas novas no `agent-api` para clientes locais com a chave:
`GET /whatsapp/pending` (fatos montados por código) e `POST /whatsapp/deliver` (conteúdo entregue ao usuário no
Telegram). O consumidor é o MCP do orquestrador do dia, cujo modelo tem shell e não deve ler texto de terceiros
(padrão *dual LLM*). Sem porta nem container novo. Achados F65–F68 em [`findings.md`](findings.md).

**Ativos.** A integridade da sessão do orquestrador (não ser instruída nem enviesada por mensagens); o conteúdo das
conversas; a política "para de ler"; o chat do Telegram.

**Atacantes.** Remetente de WhatsApp que escreve instruções no texto ou no próprio `pushName`; processo local com a
`EVI_API_KEY`; cliente local com defeito em laço.

**Fronteiras.** Remetente → Evolution → timeline local → (código) → JSON para o cliente; ou → Telegram do usuário.
Nenhum texto de terceiro atravessa para o cliente.

**Controles implementados.**

- `/whatsapp/pending`: sem prévia, sem `pushName`, sem LLM. `contato` só é o `display_name` (nome salvo pelo
  usuário, `name_source` user/vcard/agenda), passado por `sanitize_contact_name`; sem ele, `null`.
- `ref` = HMAC-SHA256 do JID canônico com chave derivada da `EVI_API_KEY`: não revela o número; só resolve contra
  as pendências atuais.
- `/whatsapp/deliver`: destino fixo `TELEGRAM_CHAT_ID`, sem `parse_mode`, marcadores removidos; recibo só com
  contagens. Recusas (404/409/422/403/503) antes de qualquer leitura; 409 dá só a quantidade de candidatos (os
  rótulos podem ser `pushName`). Política checada no JID cru e no canônico.
- Limite compartilhado com `/notify` (origem `whatsapp-entrega`, `EVI_NOTIFY_RATE_PER_HOUR`).
- `/run-task`: 500 com mensagem fixa (E2); `api_tools.jsonl` por chamada, só com nomes de parâmetros, status e
  duração (E3).
- Nome nas pendências sanitizado em `list_debts` (E6), o que vale também para a tool e o briefing do Telegram.

**Riscos residuais.**

- O cliente sabe quem espera resposta (nomes salvos pelo usuário) e há quanto tempo (F66).
- Quem tem a chave pode mandar ao Telegram do usuário conversas de contatos não bloqueados (F67).
- `/run-task` continua aceitando qualquer tool, inclusive as de leitura de texto do WhatsApp; o isolamento depende
  do cliente não chamá-las (E1, aceito; o MCP do orquestrador não as expõe).

## 16. Nome de perfil só para o painel local (evi-painel-whatsapp-perfil)

Revisão leve (task 2.1, 2026-12-03). Rota nova `GET /painel/whatsapp/pending` para o painel de bandeja do Windows
(`painel/`), que mostra os dados direto ao usuário e não tem LLM. Sem porta nem container novo. Achados F69–F70 em
[`findings.md`](findings.md).

**Ativos.** A integridade da sessão do orquestrador (§15); o número de telefone dos contatos.

**Atacantes.** Remetente que escreve instruções no próprio `pushName`; processo local (inclusive um agente com
shell) com a `EVI_API_KEY`.

**Controles implementados.**

- Duas chaves: `X-Api-Key` e `X-Painel-Key` (`EVI_PAINEL_KEY`, mínimo 16 caracteres, comparação em tempo
  constante). Sem `EVI_PAINEL_KEY` a rota responde 404.
- `perfil` só sem nome salvo, saneado por `sanitize_contact_name`; rótulo com cara de instrução vira `null`, e o
  painel o mostra como `«externo»` (escapado) e nunca o passa adiante.
- `numero` mascarado (DDD e 4 últimos dígitos).
- `/whatsapp/pending` (usada pelo MCP) não muda; o MCP não tem ferramenta para a rota nova; o orquestrador nega
  ler o `.env` da EVI e comandos com `EVI_PAINEL_KEY` ou `painel/whatsapp`.
- Uma linha por chamada em `api_tools.jsonl`, sem valores.

**Riscos residuais.**

- `EVI_PAINEL_KEY` fica no mesmo `.env` que a `EVI_API_KEY`: um agente com shell na mesma conta pode lê-la por um
  caminho que as regras de negação não pegam (F69).

## Hipóteses da revisão (2.3) — resultados

Validadas em 2026-10-13 (task 2.3); evidência detalhada em [`findings.md`](findings.md).

| # | Hipótese | Resultado |
|---|---|---|
| 1 | Docker publica `:8001` por fora do `ufw`; `DOCKER-USER` vazio; ACLs da tailnet abertas | **Confirmada, pior**: `ufw` está desligado (`/etc/ufw/ufw.conf` `ENABLED=no`) → F9. `:8001` já em `127.0.0.1` (F2 corrigido). `DOCKER-USER` não inspecionável sem root (irrelevante com binds em loopback). Tailnet: 1 peer (nó compartilhado), sem funnel; ACLs no console → ação do usuário (F26) |
| 2 | Ollama, SSH e `whatbot-redis` respondem da LAN/tailnet; SSH aceita senha | **Confirmada**: Ollama `*:11434` responde na LAN e na tailnet (F5, alto); SSH aceita `publickey,password` (F9); `whatbot-redis` responde `INFO` sem senha, e o WhatBot também publica Windmill `:8000`, Evolution `:8080`, ingress `:8090` (F10) |
| 3 | Só `/`, `/health` (e `/metrics`) sem chave; `/metrics` sem dado sensível | **Confirmada**: 16 rotas com chave, `/tools` sem chave → 401. `/metrics` só tem rotas/contagens/latência (sem PII), mas rótulo `path` cru e a spec delta não lista `/metrics` como pública → F14. `/health` expõe contagem de contatos (F25, aceito) |
| 4 | `/run-task` sem turno não apaga sem confirmação nem envia mensagens | **Confirmada**: `delete_emails*` recusam sem sessão/turno; não há tool de envio registrada. Outras escritas executam direto (por desenho; a chave é o limite) |
| 5 | `TELEGRAM_CHAT_ID` definido em produção | **Confirmada** (definido); código segue fail-open → F16 |
| 6 | JID de controle não forjável | **Parcial**: não forjável por terceiro, mas o JID de controle é um **grupo** e o autor não é checado — qualquer participante comandaria o agente (hoje o grupo tem só o usuário) → F7 |
| 7 | `.env` nunca no histórico; sem segredo em `logs/*.jsonl` | **Confirmada** (único achado do scanner é a fixture `sk-THIS…FAKE`, F24) |
| 8 | Senhas padrão em uso; diretórios 775 | **Confirmada** → F3 (3.2), F17 |
| 9 | CVE alto em dependências/imagens | **Confirmada quanto à existência**, nenhum alcançável: 5 CVEs Python (F19, bump compatível na 3.3); CVEs de imagem são do SO base (F4) |
| 10 | `/jobs/import-contacts` lê qualquer path; sem `shell=True`/SQL com entrada | **Confirmada** → F20 (baixo); S608 são falsos positivos (F23) |
| 11 | `wrap_external` total; `llm_structured` sem tools; Gemini não gratuito | `llm_structured` e demais tarefas de fundo **sem tools** (só `graph.py` faz `bind_tools`); `wrap_external` com uma lacuna desligada em produção (F22); **tier Gemini não verificável daqui** e o chat principal + embeddings usam Gemini → F6 (alto provisório, ação do usuário) |
| 12 | Gmail `modify` necessário; Windmill limpo; webhooks sem limite | `modify` **necessário** (`messages.trash`); resource `gcloud` (`cloud-platform`) configurado e sem uso → F11; usuários/tokens/senha do Windmill → ação do usuário (F12); webhooks sem limite → aceito (F28) |

Pontos "a verificar" das seções acima, resolvidos: tier Gemini → F6; escopos OAuth → F11;
ACLs Tailscale → F26; outras rotas de envio WhatsApp → nenhuma tool de envio (só resposta
ao chat de origem); spoofing do chat de controle → F7; credenciais do Windmill → F12;
`ufw`/`DOCKER-USER` → F9; SSH → F9; `.env` no histórico → não; limite de taxa → F28.
Recriação da Evolution com `WEBHOOK_GLOBAL_ENABLED=false`: confirmada no container em
execução.
