# Evolution API (WhatsApp) — EVI

## Stack

| Componente | URL |
|------------|-----|
| Evolution (host) | http://localhost:8082 |
| Manager | http://localhost:8082/manager |
| Webhook → EVI | `http://agent-api:8000/webhooks/evolution` (rede Docker) |

## Configuração automática

```bash
./scripts/setup-evolution.sh
```

Cria a instância `evi` (se não existir), aponta webhook para o agent e mostra como obter o QR.

Variáveis em `.env`:

- `EVOLUTION_API_KEY` — header `apikey` (igual ao compose)
- `EVOLUTION_SERVER_URL` — http://localhost:8082
- `EVOLUTION_INSTANCE_NAME` — padrão `evi`
- `EVOLUTION_WEBHOOK_URL` — padrão URL interna do agent

## Conectar WhatsApp

1. Abra http://localhost:8082/manager
2. Instância **evi** → **Conectar** → escanear QR (o endpoint `/instance/connect` pode retornar `count: 0`; o QR aparece no Manager)
3. Estado `open` em `./scripts/setup-evolution.sh` ou API `GET /instance/connectionState/evi`
4. Envie uma mensagem de teste; confira **`logs/evolution_webhook.jsonl` no host** (volume `./logs` → `/logs` no container) ou `./scripts/evi-test evolution`

Se o arquivo não existir no host mas o webhook responder 200, verifique logs antigos: `docker exec evi-agent-api-1 tail /tmp/evi-logs/evolution_webhook.jsonl` (antes do volume) ou recrie o `agent-api` após atualizar o compose.

### QR não aparece (Manager vazio ou `count: 0`)

A imagem **`atendai/evolution-api:v2.1.1`** costuma entrar em loop (`statusReason 405`) sem QR. O compose usa **`evoapicloud/evolution-api:v2.3.7`**.

```bash
docker compose pull evolution-api
docker compose up -d --force-recreate evolution-api
./scripts/setup-evolution.sh --reset
```

Abra http://localhost:8082/manager ou escaneie `logs/evolution_qr.png` se o script gerar o arquivo.

## Compose

`docker-compose.yml` já define webhook global e `AUTHENTICATION_API_KEY`. O script garante webhook **por instância** (necessário na v2).

## EVI_API_KEY

`EVI_API_KEY` é obrigatório (ver [`security.md`](security.md)): o script envia `X-Api-Key` no webhook **da instância**. Ao trocar a chave, rode o script **sem** `--reset` antes de recriar o agente.

O webhook **global** do compose (`WEBHOOK_GLOBAL_*`) não envia cabeçalhos, então recebe 401; só carrega eventos que o agente não usa (contatos, presença). Desligá-lo está pendente em `evi-security-review` (exige recriar o container da Evolution).

## Filtrar volume de mensagens

Na primeira conexão a Evolution pode enviar **muitas** mensagens antigas. Duas camadas de filtro:

**Evolution (fonte)** — `./scripts/setup-evolution.sh` define:
- `syncFullHistory: false` — não baixar histórico completo
- `groupsIgnore: false` — sempre; a Evolution entrega todos os grupos e o portão de ingestão do EVI (`contact_policy`) descarta os não liberados
- Webhook só com evento `MESSAGES_UPSERT`

**EVI (webhook)** — variáveis no `.env`:

| Variável | Padrão | Efeito |
|----------|--------|--------|
| `EVI_WHATSAPP_MAX_PER_WEBHOOK` | 10 | No máximo N mensagens **mais recentes** por payload |
| `EVI_WHATSAPP_MAX_AGE_DAYS` | 7 | Processa mensagem **nunca vista** (por id) com menos de N dias; mais velha é descartada (`reason: old`). Substitui `EVI_WHATSAPP_MAX_AGE_HOURS`, que não é mais lida |
| `EVI_WHATSAPP_REPLY_MAX_AGE_HOURS` | 3 | Comando do chat de controle mais velho que isso é marcado como visto e **não** é executado nem respondido (`hint: stale_control`) |
| `EVI_WHATSAPP_INCOMING_ONLY` | true | Ignora mensagens enviadas por você (`fromMe`) |
| `EVI_WHATSAPP_SKIP_GROUPS` | true | Legado: a política por contato/grupo decide (false = todos os grupos liberados) |
| `EVI_WHATSAPP_DEDUPE_IDS` | true | Não reprocessa o mesmo `message id` |

O log inclui `"step": "filter"` com contadores (`received`, `kept`, `kept_late`, `skipped_old`, etc.).

**Entrega atrasada (decisão de 2026-12-13).** Desde 2026-12-03 a Evolution entrega os
webhooks de 15 a 45 h depois do `messageTimestamp` (mediana 22,6 h, p99 43,5 h), em
ordem e em lotes; com o corte antigo de 2 h, 98% das mensagens eram descartadas. O
critério passou a ser "nunca visto + até 7 dias": 7 dias cobriu 99,8% das entregas
medidas e é a mesma janela das pendências de resposta e da retenção de logs. A
idempotência é por id (`evolution_seen_ids.json`, com lock no processo). Mensagem de
terceiro atrasada atualiza o estado da conversa e as pendências e segue para extração
(a EVI não responde terceiros). Comando do chat de controle com mais de
`EVI_WHATSAPP_REPLY_MAX_AGE_HOURS` não é executado nem respondido: uma resposta um dia
depois, fora de contexto, faz mais mal que bem; o usuário repete o pedido se ainda quiser.

IDs já vistos ficam em `logs/evolution_seen_ids.json`. Para reprocessar tudo: apague esse arquivo e reinicie só se necessário.

Depois de mudar filtros: `docker compose up -d agent-api` e opcionalmente `./scripts/setup-evolution.sh` (sem `--reset`) para atualizar settings na Evolution.

## Política por contato e grupo

Cada contato/grupo tem uma política (`contact_policy`) aplicada no portão de ingestão do webhook, antes de qualquer I/O pesado.

- **Padrão:** contato lê e pode receber mensagens da EVI; grupo não (nem leitura nem envio) até ser liberado.
- **Comandos:** `libera o grupo X`, `bloqueia o grupo X`, `/privacidade` (Telegram) para consultar/alterar.
- **Semente:** `EVI_WHATSAPP_GROUP_WHITELIST` (JIDs `@g.us`) só define os grupos que começam liberados para leitura (não para envio). Depois, a política guardada manda.
- **Evolution:** `setup-evolution.sh` sempre define `groupsIgnore=false`, para que grupos liberados depois por comando cheguem sem reconfigurar a Evolution. Isso aumenta o volume de webhooks; os de grupos não liberados são descartados antes de qualquer I/O pesado.
- **Reaplicar:** rode `./scripts/setup-evolution.sh` (sem `--reset`) uma vez para atualizar a instância existente; depois `docker compose up -d agent-api`.
- **Nota (não implementado):** para voltar a ligar `groupsIgnore`, basta editar `GROUPS_IGNORE` no script para `true` (e `GROUPS_IGNORE_PY` para `True`) e reexecutá-lo; grupos liberados deixariam de chegar.

## Canal de controle EVI (chat + digest)

Para conversar com a EVI e receber digest de pendentes **no WhatsApp** (sem ack no chat de origem):

| Variável | Exemplo |
|----------|---------|
| `EVI_WHATSAPP_CONTROL_JIDS` | `5511999999999@s.whatsapp.net` (Mensagens para mim) ou JID de grupo só seu |
| `EVI_NOTIFY_CHANNELS` | `telegram,whatsapp` |
| `EVI_WHATSAPP_REPLY_PREFIX` | `[EVI] ` (padrão) |

Suas mensagens no JID de controle vão para `/chat` e comandos de review (`listar pendentes`, `confirmar 1`, `agendados hoje`). Respostas da EVI saem com prefixo `[EVI]` e não reentram no pipeline de ingest.

## Aprendizado sobre contato (backfill)

Quando você pede *"aprenda sobre Leozao nos últimos 30 dias"*, o EVI:

1. Resolve o contato por **nome ou telefone** (sem JID)
2. Chama Evolution `POST /chat/findMessages/{instance}` para ler mensagens em cache
3. Grava na timeline do contato (`EVI_CONTACT_MEMORY_DIR`) e sintetiza o perfil (LLM)

| Variável | Padrão | Efeito |
|----------|--------|--------|
| `EVI_BACKFILL_MAX_MESSAGES` | 200 | Máximo de mensagens por importação |
| `EVI_BACKFILL_INCLUDE_FROM_ME` | true | Inclui suas respostas na timeline (`[eu] ...`) |

**Limite:** a Evolution só devolve o que está no **banco local** da instância. Com `syncFullHistory: false` (padrão do `setup-evolution.sh`), chats antigos podem não existir — nesse caso aumente o histórico na instância ou troque mensagens recentes com o contato para popular o cache.

## Contatos e mensagens recentes (Telegram / control chat)

| Tool | Uso |
|------|-----|
| `list_whatsapp_contacts` | Lista contatos (memória + **findContacts** Evolution) |
| `get_whatsapp_contact_info` | Busca por nome parcial ("pedro" → Pedro Unna) |
| `list_recent_whatsapp_messages` | Últimas mensagens WhatsApp (não e-mail) |
| `summarize_whatsapp_messages` | Resumo do dia anterior ou da semana |

| Variável | Padrão | Efeito |
|----------|--------|--------|
| `EVI_EVOLUTION_DISCOVER_CONTACTS` | true | Mescla agenda Evolution na lista de contatos |
| `EVI_WHATSAPP_RECENT_MAX_CHATS` | 30 | Chats varridos para mensagens recentes |
| `EVI_WHATSAPP_RECENT_MSG_PER_CHAT` | 15 | Mensagens por chat no resumo |

Mensagens **ingeridas** pelo webhook também passam a gravar timeline (inclui participante em grupos whitelist).
