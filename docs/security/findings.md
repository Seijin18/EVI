# Registro de achados de segurança — EVI

Change `evi-security-review`, task 2.3 (checklist do design §2, itens 1–9). Revisão
executada em 2026-10-13 sobre o sistema em execução, só leitura: nenhum segredo lido para
fora do processo que o usa (só presença, tamanho e permissões). Modelo de ameaças:
[`threat-model.md`](threat-model.md). Ferramenta: `./scripts/evi-security-scan`.

## Critério de severidade

| Severidade | Critério | Tratamento |
|---|---|---|
| **crítico** | Alcançável sem autenticação da rede (LAN/tailnet) **e** permite agir como o usuário ou ler dados pessoais/tokens | Corrigir imediatamente (hotfix), dentro do change |
| **alto** | Alcançável da rede sem autenticação com impacto em disponibilidade/recursos do host, **ou** exposição de dados pessoais a terceiro fora da política aprovada, **ou** caminho de tomada de tokens que depende só de um controle não verificado | Corrigir dentro do change; não arquivar com alto aberto sem decisão registrada |
| **médio** | Exige uma pré-condição (acesso local, chave, erro de configuração, outro projeto comprometido) e o impacto seria alto; ou falta de defesa em profundidade em controle importante | Corrigir no change se barato; senão BACKLOG |
| **baixo** | Impacto limitado ou pré-condição forte (acesso ao host, chave da API); higiene | BACKLOG ou guarda já prevista |
| **info** | Observação, falso positivo, risco aceito documentado | Registrar |

Status: `aberto` · `corrigido (<task/data>)` · `em correção (<task>)` · `BACKLOG` · `aceito`.
**ação do usuário** = depende de `sudo`, outro projeto, console externo ou login; comando em
[Ações do usuário](#ações-do-usuário).

## Resumo

| Severidade | Qtde | Abertos |
|---|---|---|
| crítico | 1 | — (F1 corrigido) |
| alto | 3 | todos corrigidos (F2, F5, F6) |
| médio | 9 | ver tabela |
| baixo | 14 | F18, F20, F22 (BACKLOG); F13, F29 e F33 corrigidos |
| info | 11 | ver tabela (F30–F32 aceitos) |

## Achados

| ID | Título | Sev. | Status | Evidência | Decisão |
|---|---|---|---|---|---|
| F1 | `agent-api` em `0.0.0.0:8002` sem `EVI_API_KEY` | crítico | corrigido (1.1, 2026-10-12) | `ss -ltn`: só `127.0.0.1:8002`; `curl localhost:8002/tools` sem chave → 401; `192.168.15.32:8002` e `100.73.36.18:8002` → recusada; container: `EVI_API_KEY` len 64 | Feito; resíduo em F8. Ação do usuário: confirmar de outra máquina |
| F2 | Windmill em `0.0.0.0:8001` (tokens OAuth Google) | alto | corrigido (3.1, 2026-10-13) | compose `127.0.0.1:8001:8000`; LAN/tailnet → recusada | Acesso remoto em `docs/remote-access.md`; credenciais: F12 |
| F3 | Segredos padrão; Qdrant sem chave | médio | corrigido (3.2, rotação aplicada 2026-10-13) | scan `secrets.env` FAIL (`EVOLUTION_API_KEY`, `POSTGRES_PASSWORD`, `WINDMILL_DB_PASSWORD`); fallbacks no compose; tudo em loopback/rede Docker | `scripts/evi-rotate-secrets` |
| F4 | Imagens sem versão fixa | médio | corrigido (3.2/4.2: qdrant v1.18.0, windmill por digest; redis/neo4j/postgres por tag major) | `qdrant:latest`, `windmill:main`; flutuantes: `redis:7-alpine`, `neo4j:5-community`, `postgres:15-alpine`. trivy (HIGH/CRITICAL): evolution C11/H253, windmill C33/H1121, neo4j C6/H548, postgres C1/H35, qdrant C7/H127, redis H4 — SO base, nada exposto fora do host | Fixar por tag/digest; SCN-SEC-06 aceita digest |
| F5 | Ollama em `*:11434` sem auth, LAN + tailnet | alto | corrigido (2026-10-19, `./scripts/evi-host-hardening ollama`: escuta só em `172.17.0.1`; LAN/tailnet/loopback recusam, container responde 200) | `OLLAMA_HOST=0.0.0.0` (override.conf do systemd); `/api/tags` responde da LAN e da tailnet; ufw desligado; API permite pull/delete e uso de GPU; EVI usa Ollama em tarefas de fundo | Bind em `172.17.0.1` (host-gateway dos containers EVI e WhatBot); sudo |
| F6 | Chat principal + embeddings via Gemini, plano da chave | alto | corrigido (2026-10-19) | Usuário confirmou faturamento ativo no plano do Gemini (pago → dados não treinam o modelo) | Manter o teto de gasto do Google |
| F7 | Chat de controle do WhatsApp é um grupo; qualquer participante comanda o agente | médio | corrigido (3.3: só `from_me` no grupo de controle) | `EVI_WHATSAPP_CONTROL_JIDS`: 1 JID `@g.us`; `evolution_parser.py` `sender = remoteJid`; canal `whatsapp_control` ∈ `USER_CHANNELS`; grupo hoje com 1 participante | 3.3: exigir `from_me=True` (ou participante = dono) + teste |
| F8 | `EVI_REQUIRE_API_KEY` default `false`; `verify_api_key` é no-op sem chave | médio | corrigido (4.1) | compose `EVI_REQUIRE_API_KEY` default false; `agent/auth.py` | 4.1: default true + recusa de subir sem chave |
| F9 | SSH aceita senha; firewall do host desligado | médio | risco aceito (2026-10-19) | Usuário não acessa o PC por SSH remoto; sem `authorized_keys`; ufw desligado; Docker passa por fora do ufw e o bind 127.0.0.1 é o controle principal | `./scripts/evi-host-hardening ssh|ufw` se isso mudar (recusa sozinho sem chave) |
| F10 | WhatBot publica portas em `0.0.0.0` no mesmo host | médio | corrigido (2026-10-19: patch aplicado com `--profile windmill --profile instagram`; 5432/6379/8000/8080/8090/11434 recusam na LAN/tailnet, loopback responde) | `whatbot-redis-1` 6379 sem senha, `windmill_server` 8000, `evolution_api` 8080, `whatbot_ingress` 8090 | Prefixar `127.0.0.1:` no compose do WhatBot |
| F11 | Escopos OAuth Google além do necessário | médio | aberto — ação do usuário | resource `u/shiba144/stupendous_gcloud` (`cloud-platform`) sem uso em código; Gmail `modify` é necessário (`messages.trash`); Calendar via conector padrão (escopo amplo) | Apagar resource gcloud e variável; conferir conta Google; Calendar mínimo → BACKLOG |
| F12 | Windmill: login/usuários/tokens | médio | corrigido (2026-10-19) | `admin@windmill.dev` / senha padrão → `Invalid login` (testado em 127.0.0.1:8000); Windmill só em loopback | Rota `telegram_to_evi` sem uso segue como item menor |
| F13 | Sem backup de dados com estado | médio | corrigido (`evi-backup-restore`, 2026-11-07); **ativação depende do usuário** criar a chave GPG e instalar os timers | `scripts/evi-backup` (cifra GPG por chave pública, retenção 7+4, verify semanal, alerta no watchdog); runbook em `docs/operations.md` | Chave pública em `EVI_BACKUP_GPG_RECIPIENT`, privada fora da máquina, `systemctl --user enable --now evi-backup*.timer` |
| F14 | `/metrics` sem chave; rótulo `path` com cardinalidade ilimitada | baixo | corrigido (4.1) | `curl localhost:8002/metrics` → 200; sem PII; `request.url.path` cru | 4.1: exigir chave e rotular por rota |
| F15 | `verify_api_key` com `!=` | baixo | corrigido (4.1) | `agent/auth.py` | `hmac.compare_digest` |
| F16 | Allowlist do Telegram fail-open | baixo | corrigido (4.1) | `telegram_handler.py` `_chat_allowed` aceita tudo se `TELEGRAM_CHAT_ID` vazio; em produção está definido | 4.1: fail-closed |
| F17 | Permissões abertas em data/logs/EVI_WORKSPACE | baixo | corrigido (2026-10-13: 750 nos diretórios; arquivos root-owned dentro seguem 644 — `sudo chown`) | 775 nos diretórios; `USER.md`/`MEMORY.md` 664; `logs/*.jsonl` 644 root:root | 3.2 (+ `sudo chown` para o que é root) |
| F18 | `agent-api` roda como root | baixo | BACKLOG | `docker exec … id` → uid=0 | `user: "1000:1000"` + posse dos volumes |
| F19 | 5 CVEs Python (pip-audit) | baixo | corrigido (3.3: pins bumpados; pip-audit limpo) | langgraph-sdk 0.4.2, multidict 6.7.1, urllib3 2.7.0 ×3; nenhuma alcançável neste uso | Bump compatível: sdk 0.4.4, multidict 6.9.1, urllib3 2.8.0 |
| F20 | `/jobs/import-contacts` lê qualquer path | baixo | BACKLOG | `vcard_import.py`; exige chave; não-vCard não devolve conteúdo | Restringir a `/workspace`, `/watched_folders` + `.vcf` |
| F21 | Logs com conteúdo integral | baixo | aceito | `evolution_webhook.jsonl`, `telegram.jsonl`; retenção 7 d / 5000 linhas; 0 linhas com padrão de segredo | Aceito |
| F22 | Resumo diário com LLM sem `wrap_external` | baixo | BACKLOG | `daily_summary.py`; só com `EVI_DAILY_SUMMARY_LLM=true` (desligado); sem tools | Envolver timeline |
| F23 | ruff `S` bloqueantes = falsos positivos | info | corrigido (4.2) | S608 em `db.py` (4) e `testing/cleanup.py` (4), `sim/runner.py` (2): interpolam constantes; S324 md5 de nome de arquivo | `noqa` com motivo; `usedforsecurity=False`; sem shell=True/eval/pickle/yaml.load no runtime |
| F24 | Histórico git: 2 falsos positivos (fixtures) | info | corrigido (4.2: allowlist) | fixture `sk-THIS…FAKE` em teste do scanner; `.env` nunca commitado | Allowlist no scanner |
| F25 | Pequenas exposições de informação | info | aceito | `/health` público: contagem de contatos, provedores; `/run-task`/`/insight` devolvem `str(e)` | Aceito (loopback + chave) |
| F26 | Tailscale: `serve` antigo; ACLs não verificadas | info | corrigido (2026-10-19) | `serve` 443 → `:8094` removido (`tailscale serve --https=443 off`; agora "No serve config"); funnel off | ACLs no console (opcional) |
| F27 | Spec base `remote-access` contradiz o delta | info | corrigido (5.1: MODIFIED no delta) | SCN-OPS-04 permite agent-api/windmill sem host IP | MODIFIED no delta antes do archive |
| F28 | Webhooks sem limite de taxa/tamanho | info | aceito | chave + só rede Docker/loopback; `MAX_PER_WEBHOOK`, dedupe, idade 2 h | Aceito |
| F29 | Nome do contato (pushName do WhatsApp) entrava sem `wrap_external` no prompt PROMISE | baixo | corrigido (4.2 do `evi-extraction-precision`, 2026-10-20) | `promise_context.build_promise_prompt` interpolava `{contact}` (e `SOBRE {contact}`) cru; o nome já passava por `sanitize_contact_name` (1 linha, 40 chars, sem marcadores, nomes com cara de instrução → neutro), tarefa sem tools | `wrap_external(contact, 'whatsapp', 60)` em `build_promise_prompt` + teste `test_contact_name_is_wrapped_in_prompt`. `task_judge` já embrulhava |
| F30 | Backoff dos juízes (DEBT/TASK) é um dict em processo; zera no restart | info | aceito | `debt_judge.py`/`task_judge.py`: após reinício o mesmo item pode ser reavaliado → chamadas pagas extras | Aceito: limitado pelo teto diário em USD (`EVI_LLM_TASK_DAILY_USD`, fail-closed) |
| F31 | Reação (👍/👎) a briefing fora dos últimos 50 snapshots é ignorada | info | aceito | `handle_briefing_reaction` só resolve o `message_id` entre os 50 snapshots mais recentes; sem resposta ao usuário, nada é gravado | Aceito: só perde feedback; sem efeito de escrita além de `feedback` |
| F32 | Veredito do juiz DEBT pode esconder uma conversa se o modelo errar para `false` | info | aceito | Só mensagens curtas e ambíguas vão ao juiz; erro/ausência de veredito = continua sendo dívida (fail-safe); eval `debt` 100% em 28 casos | Aceito: mitigado por escopo estreito, fail-safe e eval |
| F33 | pip-audit: `aiohttp==3.14.3` com 3 CVEs (correção em 3.14.4) | baixo | corrigido (2026-10-20: `agent/requirements.txt` → `aiohttp==3.14.4`; imagem reconstruída no deploy) | `./scripts/evi-security-scan --ci` → `deps.audit` FAIL: CVE-2026-111064, GHSA-2g87-pp6c-29x5, CVE-2026-111063; `agent/requirements.txt:2` | Subir para `aiohttp>=3.14.4` e rodar a suíte (change/commit à parte) |

## Checklist (design §2)

1. **Rede** — Compose só em loopback: OK (scan `binds.compose`). LAN/tailnet → 8001/8002: recusada (testado do próprio host; confirmar de outra máquina). Fora do compose: F5, F9, F10. Tailscale: F26.
2. **Autenticação/autorização** — Públicas: `/`, `/health` (F25), `/metrics` (F14). Todo o resto exige chave (scan `routes.auth`). `/run-task`: sem turno, o guard de canal libera escritas por desenho, mas a exclusão de e-mail exige sessão/turno + confirmação e não há tool de envio de mensagem; a chave é a fronteira. Webhook da Evolution: header `X-Api-Key`, só `MESSAGES_UPSERT`, webhook global desligado em 2026-10-13. Telegram: F16. Controle WhatsApp: F7.
3. **Segredos** — `.env` 600, nunca no histórico; padrões em uso (F3); permissões (F17); 0 segredos nos logs.
4. **Dependências e imagens** — F19, F4.
5. **Código** — Sem `shell=True`/`eval`/`pickle`/`yaml.load` no runtime; `subprocess` só em `testing/`; SQL só com constantes (F23); path livre em F20.
6. **LLM** — 17 tools `@guarded_write` = `WRITE_TOOLS`; só `graph.py` faz `bind_tools`, tarefas de fundo não têm tools; `wrap_external` nos caminhos de conteúdo de terceiros (lacuna F22); OpenRouter ZDR + deny fixos no código e teto diário fail-closed; Gemini F6.
7. **Dados em repouso e logs** — F21, F13, F17, F18.
8. **Integrações** — F11, F12; scripts Windmill: busca só lê, exclusão só `trash`.
9. **Operação** — `restart: unless-stopped` nos serviços; watchdog ativo; teto OpenRouter em código, chat Gemini sem teto (F6); backups F13.

## Correções propostas

F3, F17 → 3.2 · F7, F19 → 3.3 · F8, F14, F15, F16 → 4.1 · F4, F23, F24 → 4.2 · F27 → 5.1 ·
BACKLOG: F13, F18, F20, F22, F11 (Calendar).

## Ações do usuário

1. **F5** (sudo): `sudo systemctl edit ollama` → em `[Unit]`: `After=docker.service` e `Wants=docker.service`; em `[Service]`: `Environment="OLLAMA_HOST=172.17.0.1:11434"` (substitui o `0.0.0.0`); `sudo systemctl restart ollama`. Verificar: `ss -ltn 'sport = :11434'`; de dentro do container, `http://host.docker.internal:11434/api/version` responde 200; `curl -m3 http://192.168.15.32:11434/api/tags` falha. CLI no host: `export OLLAMA_HOST=172.17.0.1:11434`.
2. **F6**: ver o plano da chave em https://aistudio.google.com/apikey e informar (pago → aceito; gratuito → ativar faturamento ou trocar de provedor).
3. **F9** (sudo): instalar chave SSH primeiro (`ssh-copy-id`); depois `echo 'PasswordAuthentication no' | sudo tee /etc/ssh/sshd_config.d/10-evi-hardening.conf && sudo sshd -t && sudo systemctl restart ssh.socket`; ufw: `sudo ufw default deny incoming; sudo ufw allow from 192.168.15.0/24 to any port 22 proto tcp; sudo ufw allow in on tailscale0 to any port 22 proto tcp; sudo ufw allow from 172.16.0.0/12 to any port 11434 proto tcp; sudo ufw enable`.
4. **F10**: no `docker-compose.yml` do WhatBot prefixar `127.0.0.1:` nas portas 6379/8000/8080/8090/11434 (e pôr senha no Redis); recriar.
5. **F11**: conferir https://myaccount.google.com/connections (sem `gmail.send` nem acesso total); apagar o resource `u/shiba144/stupendous_gcloud` no Windmill e `WINDMILL_GCLOUD_RESOURCE` do `.env`.
6. **F12**: no Windmill (via túnel, ver `docs/remote-access.md`): a senha padrão de `admin@windmill.dev` não funciona; só o seu usuário existe; só tokens em uso; desativar o trigger `telegram_to_evi`.
7. **F1/F2**: de outro dispositivo da LAN/tailnet, `curl -m3 -s -o /dev/null -w '%{http_code}\n' http://192.168.15.32:8002/health` e `:8001/` devem dar `000`.
8. **F26**: `tailscale serve status`; se sem uso, `tailscale serve --https=443 off`; ACLs em https://login.tailscale.com/admin/acls.
9. Definir limite de crédito na chave do OpenRouter (https://openrouter.ai/settings/keys).

## Estado ao arquivar (2026-10-13)

Corrigidos: F1, F2, F3, F4, F7, F8, F14–F17, F19, F23, F24, F27. BACKLOG: F13, F18, F20, F22, F11
(Calendar mínimo). Aceitos: F21, F25, F28. **Em 2026-10-19:** F5, F6, F10, F12, F26 corrigidos; F9 aceito (sem SSH remoto); F11 aceito (`gmail.modify`). Revisão de código adicional
(Opus) em 3.2 (2 rodadas) e 3.3/4.1; a revisão leve passa a ser regra em `openspec/config.yaml`.
Notas das revisões: um contato 1:1 que seja o JID de controle ainda comanda o agente (por
desenho — o JID de controle é confiável), e texto encaminhado dentro de uma mensagem `from_me`
é tratado como comando.

## Atualização de 2026-10-19

- **F11 (parcial):** o app OAuth foi publicado em **Produção** (fim da expiração de 7 dias; ver
  [`docs/google-oauth.md`](../google-oauth.md)). Os recursos Google foram recriados
  (`calendar`, `gtasks`, `gmail`); `gmail.modify` segue necessário e inclui, tecnicamente, a permissão
  de enviar — **risco aceito** (o EVI não tem ferramenta de envio). Reapareceu um recurso `gcloud`
  (`cloud-platform`) sem uso: apagar no Windmill e remover `WINDMILL_GCLOUD_RESOURCE` do `.env`.
- **Exposição pública:** o repositório `Seijin18/EVI` é público; só a branch `gh-pages` (página inicial e
  política de privacidade) foi publicada. **Não** dar `push` da `main` sem revisar: ela contém este
  registro, o modelo de ameaças e as revisões de uso.
- **Incidente operacional:** ao gravar as configurações OAuth da instância do Windmill com o formato
  errado do corpo (`{...}` em vez de `{"value": {...}}`), a configuração foi zerada por ~1 min e
  restaurada da cópia (`data/backups/windmill-oauths-pre-gmail-scopes-*`, 0600). Procedimento correto
  em `docs/google-oauth.md`.
- **F5 corrigido** no mesmo dia (o drop-in precisa se chamar `zz-evi-bind.conf`: o systemd lê em ordem alfabética e o `override.conf` com `0.0.0.0` vencia a primeira versão). No host, o CLI do Ollama passa a precisar de `export OLLAMA_HOST=172.17.0.1:11434`.
- **F10 corrigido** (WhatBot): o `docker compose up -d` sem profile ignora `windmill-server` e `whatbot-ingress`; é preciso `--profile windmill --profile instagram` para recriá-los com as portas novas.
- **Fechados em 2026-10-19:** F6 (faturamento do Gemini confirmado pelo usuário), F12 (senha padrão do Windmill recusada), F26 (`tailscale serve --https=443 off`). F9 aceito: sem acesso SSH remoto, o bind em loopback é o controle principal. Nada aberto além de F13/F18/F20/F22 (BACKLOG).

## Atualização de 2026-10-20 — `evi-task-complete`

Nova tool de escrita `complete_tasks` (conclui tarefas do Google Tasks). Classificada em
`write_guard.WRITE_TOOLS` + `@guarded_write`: bloqueada em turnos de job, agendados e de conteúdo
externo (coberta por `test_write_tool_blocked_in_job_turn`). Sem rota, porta, segredo ou escopo OAuth
novos (`gtasks` já cobre PATCH). Conclusão é reversível no Google Tasks. `./scripts/evi-security-scan`:
sem achado novo; o único FAIL (`deps.audit`: certifi PYSEC-2026-4320, correção 2026.10.19) já existia.

## Atualização de 2026-10-21 — limpeza

- **F11:** o recurso `gcloud` (`stupendous_gcloud`) já não existe no Windmill (só `gtasks`, `gmail`,
  `gcontacts`, `calendar`) e `WINDMILL_GCLOUD_RESOURCE` não está no `.env`. Resta conferir o acesso do app
  em https://myaccount.google.com/connections (ação do usuário).
- **F13 (parcial):** `data/postgres.bak-20260812-055124` e `data/postgres.broken-20260812` (cópias sem cifra
  de 12/08, anteriores ao banco atual) foram apagadas. Backup diário + teste de restore continua aberto.
- **Limite de crédito do OpenRouter** definido pelo usuário (item 9 das ações).
- **F34 (info, aceito):** os 49 avisos `ruff --select S` do `agent/` são falsos positivos ou benignos:
  S310 (`urlopen` só com URLs de Telegram/Evolution vindas de configuração, nunca de entrada do usuário
  ou do LLM), S108 (`/tmp/evi-logs` é só o padrão; o compose define `EVI_LOG_DIR=/logs`), S105
  (`_CLOSING_TOKEN` é uma regex), S110/S112 (`except: pass` de observabilidade). Sem S102/S307/S602/S604/S605/S608.
- **F35 (baixo, corrigido):** `deps.audit` — `certifi` PYSEC-2026-4320; `agent/requirements.txt` → `certifi==2026.10.19`,
  imagem reconstruída. `pip-audit -r agent/requirements.txt`: nenhuma vulnerabilidade conhecida. O `pip-audit`
  do ambiente `.venv` (dev) ainda lista pacotes defasados (`langgraph-sdk`, `multidict`) que não estão no pin de produção.

## Atualização de 2026-11-07 — `evi-contact-policy` (task 3.2)

Revisão leve da superfície nova (modelo de ameaças §9). Sem rota, porta, segredo, escopo OAuth ou container
novos; nenhuma tool de política exposta ao LLM. Achados:

- **F36 (baixo, corrigido):** `messaging/factory.get_messaging().send_text` não passava pela guarda de
  envio de política. Corrigido: `EvolutionClient.send_text` (`agent/messaging/evolution.py`) aplica
  `contact_policy.send_allowed` (controle sempre permitido; falha de política fecha; `policy_send_blocked`;
  log só com hash curto); `send_whatsapp_text` mantém a checagem (defesa em profundidade). Testes em
  `tests/unit/test_evolution_client.py`.
- **F37 (baixo, aceito):** o purge não cobre `messages`, `turn_log`, `session_tool_snapshots`, `briefing_log`,
  lembretes/tarefas já criados, Qdrant/RAG, `EVI_WORKSPACE/memory`, o cache do resumo (expira), mensagens ainda
  retidas pela Evolution (backfill ao vivo após "volta a ler" pode trazê-las de volta) e uma janela estreita de
  corrida com webhook em voo; purgar grupo sem linha de política não grava `purged_at`. Declarado no design.
- **F38 (info, aceito):** sem banco e sem linha conhecida do JID, o portão falha fechado e a mensagem é
  perdida (a Evolution não reentrega). Decisão de design: privacidade acima de uma mensagem perdida.
- **F39 (info, aceito):** "para de ler X" falado (voz) vai ao LLM, que não tem tool de política: falso
  negativo, não é furo (o usuário precisa usar o comando de texto).
- **F40 (info, nota):** política e cache de 60 s vivem em memória por processo; o Dockerfile roda um único
  worker `uvicorn`. Com vários workers, o snapshot/cache poderia divergir por até o TTL.

- **F41 (info, falso positivo — tratado):** `ruff.blocking` S608 em `agent/db.py:2359` (`set_contact_policy`):
  o f-string só interpola `conflict`, constante escolhida em código; valores parametrizados (`%s`). Tratado
  com `# noqa: S608` com motivo, como em F23; SQL inalterado.
- **deps.audit (corrigido):** `agent/requirements.txt` → `langgraph-sdk==0.4.6` (CVE-2026-118667, antes 0.4.4)
  e `pyasn1==0.6.5` (4 CVEs, antes 0.6.4). Resolução validada com `pip install --dry-run` em venv descartável;
  imagem reconstruída no deploy.

`./scripts/evi-security-scan` (2026-11-07): PASS=12 WARN=1 FAIL=2. FAIL `ruff.blocking` = F41 (do change,
falso positivo). FAIL `deps.audit` = `langgraph-sdk` 0.4.4 (CVE-2026-118667, fix 0.4.6) e `pyasn1` 0.6.4
(4 CVEs, fix 0.6.5): pins de `agent/requirements.txt` já existentes, não causados pelo change; bump à parte.
Nenhum achado de binds, segredos, permissões, git ou rotas.

Re-execução após as correções: `./scripts/evi-security-scan` PASS=14 WARN=1 FAIL=0.

## Atualização de 2026-11-07 — `evi-conversation-search` (task 4.1)

Revisão leve da tool `search_whatsapp_conversation` (modelo de ameaças §10). Sem rota, porta, segredo, escopo
OAuth ou container novos. Achados:

- **F42 (baixo, aceito):** o texto de terceiros da timeline chega ao LLM por design. Mitigado por delimitação
  (`wrap_external` nos trechos e no rótulo do contato), política de leitura antes de ler, resolução só local e
  limites (resposta ≤ 3000, termo ≤ 100); `SIM-CSR-03` prova que uma instrução embutida não apaga nem envia nada.
- **F43 (info, limitação funcional):** a busca olha só os primeiros 400-500 caracteres de cada mensagem (limite
  do `text_preview` gravado na timeline); um termo no fim de uma mensagem longa não é achado.
- **F44 (info, nota):** `ok=False` apenas para `bad_term`; `no_history`, `no_match`, `policy_blocked` e contato
  não encontrado são resultados válidos (`ok=True`), para não parecerem falha da tool.

## Atualização de 2026-11-07 — `evi-backup-restore` (task 3.2)

Revisão leve do backup cifrado (modelo de ameaças §11). F13 fechado (ativação depende de o usuário criar a
chave GPG e instalar os timers). Novos achados:

- **F45 (baixo, pendência do usuário):** `data/backups/` guarda cópias antigas em texto puro (cópias do `.env`,
  JSON de contatos, tabela `whatsapp_contacts_pre_identity_*` no Postgres). Não fazem parte do backup cifrado
  e não foram tocadas: cifrar (`gpg -e`) ou apagar.
- **F46 (info, pendente até a 3.3):** a restauração completa nunca foi exercitada contra o banco real; só com
  fixtures/chave efêmera. A task 3.3 prova o pipeline com chave efêmera; a prova com a chave do usuário
  (`--verify --verify-key`) segue sendo o teste mensal.
- **F47 (info, aceito):** integridade sem assinatura: trocar arquivos e `MANIFEST.json` por outros cifrados
  para a mesma chave pública não é detectável sem a privada.
- **F48 (info, aceito):** com o host desligado ou `make down` o watchdog não roda e não há alerta de backup
  atrasado; lacuna documentada no runbook.

## Atualização de 2026-11-07 — `evi-answer-validation` (task 4.1)

Revisão leve (modelo de ameaças §12). Novos achados:

- **F49 (baixo, aceito):** o juiz amostral envia trechos de e-mail/agenda/contatos de terceiros ao OpenRouter
  (~10 % dos turnos, **apenas se o usuário ligar o juiz: vem desligado por padrão**). Aceito pela decisão de ZDR + teto; mitigado por provedor forçado com `zdr`/`data_collection=deny`,
  amostragem, truncagem (1500×8), redação de tokens/chaves e `wrap_external`. A nota pode ser manipulada por
  terceiros, mas só afeta métricas.
- **F50 (baixo, documentado):** teto inconsistente: o código aplica US$ 0,10/dia por tarefa-soma e o texto da decisão
  diz US$ 5/mês. O código é mais restritivo no dia; não há trava mensal.
- **F51 (info, mitigado):** falsos positivos do verificador podem trocar uma resposta correta se o `rewrite` for
  ligado. Desligado por padrão; só `action_without_tool` de 1ª pessoa sem escrita bem-sucedida; ligar só após a janela
  de medição.
- **F52 (baixo, mitigado):** o override de simulação por arquivo no workspace depende de `EVI_SIM=1`; mitigado por
  exigir `EVI_WORKSPACE` em `/tmp/evi-sim-*`.
- **F53 (info, limitação funcional):** o verificador não cobre mentiras sem verbo de ação nem dados inventados em
  texto sem datas/números.

## Atualização de 2026-11-07 — evi-study-calendar (task 3.2)

Revisão leve (modelo de ameaças §13). Novos achados:

- **F54 (baixo, mitigado):** texto de documentos de terceiros chega ao LLM via RAG. Delimitado com `wrap_external`
  (cabeçalho dentro do bloco), sem tool de estudo para o LLM; não eliminado. Embedding vai à nuvem se o provedor
  for nuvem.
- **F55 (baixo, mitigado):** arquivos de terceiros são gravados em disco e parseados. Escrita confinada (descritores,
  sem symlink, `O_EXCL`, nome ASCII, extensões permitidas); parser em subprocesso com rlimits, timeout e teto de saída.
- **F56 (baixo, mitigado):** evento criado no Google cujo retorno deu timeout pode duplicar; a mensagem manda verificar.
- **F57 (info/baixo, mitigado):** o escopo OAuth `calendar.events` permite alterar/apagar qualquer evento da conta;
  mitigado por usar só `event_id` guardado pelo fluxo e agenda secundária obrigatória.
- **F58 (info):** dependências novas (python-docx, python-pptx, lxml, pillow); pip-audit limpo.
- **F59 (info):** `reindex_pending` não é agendado e itens permanentemente `sem_indice` podem ocupar o lote.
- **F60 (info, ação do usuário):** o deploy dos scripts Windmill e a criação da agenda "Estudos" dependem do usuário.

Resumo: +4 baixo (F54–F56 e F57 contado como baixo), +3 info (F58–F60); as linhas da tabela acima não foram recontadas.

## Atualização de 2026-11-30 — evi-notify-endpoint (task 2.1)

Revisão leve (modelo de ameaças §14). Nova rota `POST /notify`, sem LLM, só para o chat do usuário. Novos achados:

- **F61 (baixo, aceito):** quem tem a `EVI_API_KEY` pode mandar avisos ao usuário e trocar o `source` para contornar
  o limite por origem. Aceito: a mesma chave já dá `/run-task` (qualquer tool); destino fixo, texto cru, ≤ 1000
  caracteres, sem LLM.
- **F62 (info):** a `EVI_API_KEY` passa a ser lida também pelo `notify.py` do orquestrador (no host, mesmo usuário
  que já lê o `.env`). Rotação da chave (`scripts/evi-rotate-secrets`) continua valendo sem mudança no cliente.
- **F63 (info):** o limite por origem é em memória e zera no restart do `agent-api`. Aceito para um limite contra
  laço acidental.

- **F64 (info, ambiente):** desde 2026-11-30 a stack roda no Windows (Docker Desktop + WSL2). Pelos binds do NTFS,
  `.env`, `data/` e `logs/` aparecem como `777` dentro dos containers, e o scan marca `perms.*` como FAIL. A proteção
  real passa a ser a ACL do Windows (pasta do usuário); o scan não sabe ler ACL do Windows. Postgres e Qdrant ficam
  em volumes do Docker (override local), não em bind.

Resumo: +1 baixo (F61), +3 info (F62–F64); as linhas da tabela acima não foram recontadas.

## Atualização de 2026-12-01 — evi-whatsapp-isolation (task 3.1)

Revisão leve (modelo de ameaças §15). Origem: verificação de segurança do MCP do orquestrador
(`orquestrador/docs/seguranca-mcp-evi.md`, achados E2, E3 e E6).

- **F65 (baixo, corrigido):** `list_reply_debts` punha o nome do contato fora de `«externo»`; sem nome salvo é o
  `pushName`, escolhido pelo remetente (até 256 caracteres). Agora `list_debts` passa o nome por
  `sanitize_contact_name` (vale para a tool, o briefing e `/whatsapp/pending`). (E6)
- **F66 (info, aceito):** `/whatsapp/pending` revela ao cliente quem espera resposta (nome salvo pelo usuário) e há
  quanto tempo. O nome é do próprio usuário; prévia e `pushName` não saem.
- **F67 (baixo, aceito):** quem tem a `EVI_API_KEY` pode pedir que conversas de contatos não bloqueados sejam
  enviadas ao Telegram do usuário. O destino é fixo e o limite por hora vale; é poder menor que o de `/run-task`.
- **F68 (baixo, corrigido):** `/run-task` devolvia `str(e)` no 500 (E2) e não deixava registro (E3). Agora a
  mensagem é fixa, a exceção vai para o log do container e cada chamada gera uma linha em `api_tools.jsonl`, sem
  valores.

Resumo: +3 baixo (F65, F67, F68), +1 info (F66); as linhas da tabela acima não foram recontadas.

## Atualização de 2026-12-03 — evi-painel-whatsapp-perfil (task 2.1)
Revisão leve (modelo de ameaças §16). Rota `GET /painel/whatsapp/pending`, só para o painel local do Windows.

- **F69 (baixo, aceito):** `EVI_PAINEL_KEY` mora no `.env`, legível por qualquer processo do usuário (mesmo caso do
  E4 do orquestrador). As regras de negação do orquestrador filtram por padrão de texto e não fecham todos os
  caminhos. Com a chave, o que se obtém é o nome de perfil saneado e o número mascarado de quem espera resposta.
- **F70 (info, aceito):** a rota devolve o DDD e os 4 últimos dígitos do número. Basta para o usuário reconhecer o
  contato e não identifica o número inteiro.

Resumo: +1 baixo (F69), +1 info (F70).
