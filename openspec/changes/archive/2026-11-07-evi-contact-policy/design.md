## Context

- Webhook Evolution (`agent/main.py`, ~l. 477–720): `parse_evolution_webhook` → laço que separa
  controle, áudio e `ingest_raw` → `track_conversation` + `capture_promises` (**antes** do filtro)
  → `filter_for_processing` (grupos, `fromMe`, idade, dedupe) → `WhatsAppProcessor` (extração
  LLM) → `message_timeline.record_whatsapp_messages` → compromissos/grafo/notificação.
- O parser já grava o alias `@lid`↔telefone (`contact_identity.record_alias_from_message`), que
  é só identidade, sem conteúdo. O JID canônico vem de `contact_identity.canonical_jid`.
- Trace `logs/evolution_webhook.jsonl`: itens descartados levam `raw_preview` (80 caracteres).
- Grupos: `EVI_WHATSAPP_SKIP_GROUPS` (padrão true) + `EVI_WHATSAPP_GROUP_WHITELIST`, lidos em
  `evolution_filter._parse_group_whitelist` e em `evolution_discovery` (l. 252/258/338).
  `setup-evolution.sh` só desliga `groupsIgnore` quando há whitelist.
- Envio: `evolution_client.send_whatsapp_text` → `messaging/evolution.py:send_text`. Hoje só é
  usado para o chat de controle, sem guarda de destinatário.
- Comandos determinísticos: `chat_commands.try_chat_command` e os `try_*_reply` do
  `telegram_handler.process_telegram_update`; confirmação com "sim" na mensagem seguinte já
  existe no fluxo de exclusão de e-mail (`evi-prompt-injection-model`).

## Decisions

### 1. Modelo
`contact_policy(jid text primary key, kind text check in ('direct','group'), ingest bool, send bool,
label text, updated_at timestamptz, updated_by text)`. A **ausência de linha = padrão**:
`direct` → `ingest=true, send=true`; `group` → `ingest=false, send=false`. `send=true` aqui só
significa "não bloqueado". Enviar a terceiros continua proibido até `evi-direct-send`; a guarda
deste change é uma camada a mais, não uma autorização. O JID é sempre o canônico
(`canonical_jid`), então `@lid` e telefone compartilham a política.

`contact_policy.py`: `ingest_allowed(jid)`, `send_allowed(jid)`, `set_policy(jid, *, ingest=None,
send=None, by)`, `list_restricted()`, cache em memória de 60 s invalidado por `set_policy`.

### 2. Portão de ingestão
No laço do webhook, **antes** de separar `ingest_raw`/áudio: se `not ingest_allowed(remote_jid)`,
a mensagem é descartada com trace `{step: drop, reason: policy, is_group, sender_hash}`, **sem**
`raw_preview` nem texto. Vale para mensagens recebidas e `fromMe` (a conversa inteira some).
O chat de controle não passa pelo portão. O filtro de grupos do `evolution_filter` passa a
perguntar a `ingest_allowed` em vez da whitelist. `EVI_WHATSAPP_SKIP_GROUPS=false` continua
significando "todos os grupos liberados" (compatibilidade), mas o padrão segue true.

### 3. Semente e Evolution
Na migração, cada JID de `EVI_WHATSAPP_GROUP_WHITELIST` vira linha `group, ingest=true,
send=false, updated_by='env-seed'`, só se ainda não existir. `setup-evolution.sh` passa a
`groupsIgnore=false` sempre: a Evolution entrega os grupos e o portão descarta. O custo é
CPU de webhook (sem LLM, sem gravação). O `.env.example` marca a whitelist como "semente
inicial; use os comandos". `evolution_discovery` lê a política.

### 4. Guarda de envio
`send_whatsapp_text(jid, text)`: se o destino não é JID de controle e `not send_allowed(jid)`,
não envia, registra `reason: policy_send_blocked` e devolve falha (`ToolResult` com `ok=False`).
Grupo sem linha = bloqueado.

### 5. Comandos (Telegram, determinísticos)
| Texto | Efeito |
|---|---|
| `para de ler <alvo>` / `volta a ler <alvo>` | `ingest` off/on |
| `não envia para <alvo>` / `pode enviar para <alvo>` | `send` off/on |
| `libera o grupo <nome>` / `bloqueia o grupo <nome>` | grupo `ingest` on/off (`send` de grupo só por comando explícito `pode enviar para o grupo <nome>`) |
| `/privacidade` | contatos com leitura ou envio bloqueado e grupos liberados |

`<alvo>`: nome (agenda/contatos conhecidos, `contact_names`), número (`+55…`, com ou sem DDI) ou
nome de grupo (`evolution_discovery`, só leitura de metadados). A resolução é feita em código.
Com 0 resultados: "não achei". Com mais de 1: lista numerada para escolher. Com exatamente 1:
pede confirmação com **nome + número/JID** e botões ✅/✖ (mesmo mecanismo de `callback_data`
do briefing, prefixo novo `p1:`). Nada muda sem o ✅.

### 6. Apagar o que já foi guardado
Ao confirmar `para de ler`, a resposta pergunta "Apagar o que já guardei de <nome>? (timeline,
perfil, pendências)". Com ✅, `contact_policy.purge(jid)`:
- remove o diretório do contato em `contact_filesystem` (timeline e `profile.md`);
- apaga as linhas do JID (e aliases) em `wa_conversation_state`, `pending_commitments`
  (`source_chat`), `awaiting_dismissed` e nos vereditos dos juízes;
- registra no trace `purge` com contagens, sem conteúdo.

Neo4j (perfil `graph`, opcional) fica fora: o change registra o JID como pendência de limpeza
manual, se o perfil estiver ativo. Snapshots de briefing já enviados não são reescritos.

### 7. Sem LLM
Nenhum passo chama modelo. A simulação usa `--llm fill`; os passos de política não geram
chamadas, então o custo só aparece se a mensagem liberada passar pela extração existente.

## Riscos

- **Mais webhooks de grupo** com `groupsIgnore=false`: são descartados antes de qualquer I/O
  pesado. Se o volume incomodar, dá para voltar a ligar `groupsIgnore` quando não houver grupo
  liberado (anotado, sem implementar).
- **Nome ambíguo** pode bloquear a pessoa errada: por isso a confirmação mostra o número.
- **Apagar é irreversível**: só com ✅ explícito na mensagem seguinte, nunca disparado por
  conteúdo externo (guarda de origem do turno).

## Out of scope

E-mail; escopo "só arquivos"; envio direto; tela; limpeza automática do Neo4j.

## RAM

Sem container novo. Tabela pequena (dezenas de linhas) + cache em memória.

## Sincronização com o código (2026-11-07)

Conferido contra o código atual antes de implementar; as decisões acima valem, com estas correções:

- `send_whatsapp_text` (`evolution_client.py:19`) devolve `SendResult` (não `ToolResult`) e **tem vários
  chamadores** além do chat de controle (`whatsapp_control`, `heartbeat`, `slow_ack`,
  `commitment_capture_notify`, `contact_learn_cron`, `commitment_review/deliver`). A guarda devolve
  `SendResult` de falha com `reason=policy_send_blocked`; o JID de controle passa sempre, e a task 1.3
  confere que nenhum chamador existente envia a destino que passe a ser bloqueado.
- Portão de ingestão entra em `agent/main.py` antes do tratamento de áudio/`ingest_raw` (~l. 592) e do
  `track_conversation` (~l. 603), logo após o parse (`parse_evolution_webhook`, ~l. 500).
- `setup-evolution.sh` hoje só põe `groupsIgnore=false` com whitelist (l. 27–31, usado em 83 e 110) e a
  spec `messaging-whatsapp` descreve esse comportamento condicional: o delta já o modifica.
- Vereditos dos juízes são colunas de `wa_conversation_state` (`judge_in_id`, `judge_needs_reply`,
  `judge_at`): o purge faz `DELETE` da linha do JID (e aliases), não de tabela própria.
- Diretório do contato: `$EVI_CONTACT_MEMORY_DIR/contacts/<jid sanitizado>`; o purge monta o caminho com
  `sanitize_jid` **por alias** (cobre diretórios de `@lid` órfãos), confere que ele é um diretório real, não
  symlink, dentro da raiz resolvida, e só então apaga.
- Callbacks: hoje todo `callback_query` vai para `handle_briefing_callback`; a task 2.1 adiciona o ramo
  `p1:` no despacho de `process_telegram_update` antes dele.
- Linhas citadas de `evolution_discovery` mudaram (260/266/346).

### Modo de falha e consistência (decidido em 2026-11-07, revisão da task 1.1)

- **Banco indisponível**: `ingest_allowed` e `send_allowed` usam a **última linha conhecida** do JID (o cache
  guarda a entrada expirada só para isso). Sem nenhuma linha vista para o JID, **falham fechado** (False)
  para qualquer JID que não seja o de controle: privacidade vale mais que uma mensagem perdida (a Evolution
  não reentrega, mas com o banco fora o estado, as promessas e as dívidas já não funcionam de qualquer forma).
- **Identidade `@lid`**: a consulta olha a linha do JID original **e** a do canônico; vale a mais
  restritiva. Assim uma política gravada sob `@lid` antes de o alias ser conhecido não é perdida.
- **Corrida**: `set_policy` grava a linha nova direto no cache (e sobe um contador de geração); uma leitura
  que começou antes não sobrescreve a escrita mais nova.
- **Padrão efetivo** (com `EVI_WHATSAPP_SKIP_GROUPS=false` o grupo sem linha ingere) é o mesmo em
  `ingest_allowed` e no merge parcial de `set_policy`.
- **Semente**: preguiçosa (primeira consulta, `set_policy` ou `list_restricted`), protegida por trava e por
  `soft_fail`: falha na semente não muda o resultado da consulta.

### Leitura e escrita derivadas (decidido em 2026-11-07, revisão da task 1.2)

- **"Para de ler" vale também para o que já está guardado** até o usuário apagar (2.3) ou liberar: as
  leituras centrais de timeline/perfil/resumos (`contact_filesystem.read_*`) e quem as consome (conhecimento
  do contato, contexto do chat, resumo diário, aprendizado) devolvem vazio para JID com leitura bloqueada.
  Variantes `_raw` (internas) existem para migração/merge/purge.
- **Todo caminho que grava** passa pela política: webhook, backfill da Evolution e **replay de compromissos
  a partir do log** (`commitment_replay`). Bloqueado → nada lido do log, nenhuma chamada de LLM.
- **`@lid` órfão**: ao aprender um alias (`record_alias`), a política gravada sob o `@lid` migra para o JID do
  telefone (a mais restritiva vence). Até o alias ser aprendido, o bloqueio vale só para o `@lid`.
- `prefetch()` (uma consulta por lote) e disjuntor de 5 s após erro de banco; snapshot truncado nunca vale
  como completo. `sender_hash` do trace é HMAC com chave local.
- Limitação registrada: `messaging/factory.get_messaging().send_text` não passa pela guarda de envio
  (sem chamadores de produção hoje) — entra na revisão de segurança (3.2).

### Purge: garantias e limites (decidido em 2026-11-07, revisão da task 2.3)

- **Só enquanto o bloqueio vale**: o ✅ do purge é recusado se a leitura voltou (`volta a ler`) entre os dois
  toques. Recusa também qualquer JID de controle alcançado por alias.
- **Honesto na falha**: banco primeiro, depois diretórios; falha em diretório devolve `partial` com o que não
  foi apagado, nunca "apaguei" liso.
- **O log de webhook não desfaz o purge**: `contact_policy.purged_at` marca a hora; `commitment_replay` e o
  backfill do log ignoram linhas com `ts <= purged_at`.
- **Limites conhecidos (não cobertos)**: `messages` (histórico do chat), `turn_log`, `session_tool_snapshots`,
  `briefing_log`, lembretes/tarefas já criados a partir de compromissos, Qdrant/RAG, `EVI_WORKSPACE/memory`,
  o cache em memória do resumo (expira), mensagens ainda retidas pela própria Evolution (um backfill ao vivo
  depois de "volta a ler" pode trazê-las de volta) e uma janela estreita de corrida com webhook em voo.
  Purgar um grupo sem linha de política não grava `purged_at`.
