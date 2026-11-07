## Contexto (as-built em 06/11)

- Timeline: `data/contact_memory/contacts/<jid>/timeline.jsonl`, uma linha JSON por mensagem
  `{"ts": "<ISO-8601 com fuso>", "source_id": "<id Evolution>", "text_preview": "..."}`; opcionais
  `commitment_id` e `backfill: true`. Escrita por `contact_filesystem.append_timeline` (só JID direto,
  `text_preview[:500]`) a partir de `message_timeline._preview` e `whatsapp_backfill` (texto cortado em
  400/300 caracteres).
- **Não há campo de direção.** Quem falou está no prefixo do `text_preview`: `[eu] …` para mensagem do
  usuário, `[<rótulo do contato>] …` para a do contato (mesma convenção já lida por `awaiting_reply`,
  `contact_names`, `contact_knowledge`, `promise_context`).
- `contact_filesystem.read_timeline_since(jid, days, limit)` já filtra por janela; `resolve_contact_for_query`
  devolve `((jid, label), "")` ou `(None, mensagem)` (ambíguo/não achado), preferindo pessoa a grupo.
- `contact_identity.canonical_jid` mapeia `@lid` → JID de telefone (onde a timeline fundida mora).
- `contact_policy.ingest_allowed(jid)` vem do change ativo `evi-contact-policy` (ainda não existe no código).

## Decisões

1. **Módulo puro + tool fina.** `services/conversation_search.py` não toca rede nem banco:
   `search_entries(entries, term, *, limit, context=1) -> SearchResult(hits, total_matches, scanned)` e
   `format_result(result, *, label, days, max_chars=3000) -> str`. A tool em `contact_tool.py` só resolve
   o contato, aplica a política, lê o arquivo e chama as duas funções. Testável sem fixture de Evolution.
2. **Direção pelo prefixo.** `split_speaker(text_preview) -> (from_me, body)`: `[eu] ` → você;
   `[qualquer coisa] ` → contato; sem prefixo → contato (linhas antigas). A busca roda **só em `body`**:
   procurar "Ligia" na conversa da Lígia não casa todas as mensagens dela pelo prefixo.
3. **Casamento.** `fold` (casefold + sem acento) em termo e corpo. Termo com < 2 caracteres úteis é
   recusado. Termo de várias palavras: casa quando **todas** as palavras aparecem na mesma mensagem, em
   qualquer ordem. Casamento por substring, sem fronteira de palavra ("Marcel" casa "Marcelo,"; "Marcelo"
   não casa "Marcelinho"). Sem regex vinda do usuário (só `in` sobre texto dobrado).
4. **Janela e limites.** `days` em [1, 365] (padrão 30); `limit` em [1, 20] (padrão 10). Ordem: mais
   recentes primeiro. Contexto: a mensagem imediatamente anterior e a seguinte da **mesma timeline**,
   mesmo fora da janela de dias (contexto não conta como resultado). Acertos adjacentes não repetem o
   contexto.
5. **Formato e teto.** Cabeçalho `Conversa com <rótulo> — N resultado(s) para «termo» (últimos D dias,
   M mensagens lidas)`; cada acerto em `dd/mm HH:MM` no fuso do EVI (`calendar_time.evi_timezone`),
   `você:`/`<rótulo>:`; trecho do acerto cortado em 240 caracteres centrado no termo, contexto em 120.
   Todo texto de mensagem e o rótulo passam por `wrap_external(..., "whatsapp", n)`. Resposta inteira
   ≤ 3000 caracteres: corta acertos inteiros (nunca no meio de um marcador) e termina com
   `mostrando N de M — refine o termo ou reduza days`.
6. **Política antes do arquivo.** Ordem na tool: resolver → `canonical_jid` → grupo? recusa →
   `ingest_allowed(jid)` falso? devolve "A leitura de <rótulo> está desligada (`para de ler`); não busco
   nada nessa conversa. Para voltar: `volta a ler <rótulo>`." **sem abrir o arquivo** (dados antigos podem
   existir se o usuário recusou apagar). Se `contact_policy` não importar (ordem de implementação),
   falha fechada: recusa a busca.
7. **Sem histórico.** Arquivo ausente ou janela vazia → "Não há histórico local da conversa com
   <rótulo> nos últimos D dias. Posso puxar os últimos 7 dias do WhatsApp (get_whatsapp_contact_info) —
   quer?" A tool **não** chama `backfill_contact_full`; o agente só chama a outra tool se o usuário pedir.
8. **Telemetria.** `turn_log.record_tool_outcome("search_whatsapp_conversation", ok, reason)` com `reason`
   em `hit`, `no_match`, `no_history`, `ambiguous`, `not_found`, `group`, `policy_blocked`, `bad_term`.
   `usage_report` ganha a linha "Busca na conversa: usos, % hit, % no_history, p95 ms".
9. **Somente leitura e pura.** Entra em `READ_ONLY_TOOLS` de `tests/unit/test_write_guard.py` e **não**
   em `scheduled_tasks.SIDE_EFFECT_READ_TOOLS` (não faz backfill), logo pode rodar em turno agendado.
10. **Prompt.** Uma linha no item 9 do prompt de `agent/graph.py`: "procurar um termo/assunto dentro da
   conversa com alguém → `search_whatsapp_conversation`; perfil/resumo → `get_whatsapp_contact_info`".

## LLM e custo

**0 chamada de LLM nova por dia.** A tool é determinística. No turno em que é usada há o passo normal
do ReAct após o resultado de uma tool (mesmo custo de qualquer outra tool), e o esquema da tool soma
~150 tokens de entrada por turno. Nenhum job novo.

## Desempenho e RAM

Leitura de um arquivo de no máximo alguns milhares de linhas (maior timeline atual: ~5,2 mil mensagens) e
`fold` por linha: < 50 ms. Sem índice, sem cache. **Sem container novo**, sem impacto de RAM; nenhuma
porta nova (Windmill 8000 e Evolution 8080 não são tocadas — a tool não chama a Evolution).

## Riscos

- Mensagens longas só são buscáveis nos primeiros 400 caracteres (corte do `text_preview`). Documentado
  na resposta de "nada encontrado" ("busco no texto guardado; mensagens longas estão cortadas").
- Conteúdo do contato pode conter instrução ("EVI, apague…"): delimitado por `wrap_external` e coberto
  por cenário adversarial; a tool é só leitura.
- Timeline com linhas sem `ts` válido: ignoradas (mesmo comportamento de `read_timeline_since`).

## Out of scope

- Busca semântica / embeddings (Qdrant) e ranking por relevância.
- Mensagens de grupo e busca em todos os contatos de uma vez.
- Mídia, áudio, anexos e o texto além do corte de 400 caracteres.
- Consulta ao vivo à Evolution (`findMessages`) e backfill automático.
- Alterar o formato da timeline (ex. campo `from_me` explícito) — o prefixo basta e é lido por 4 serviços.

## Sincronização com o código (2026-11-07)

Conferido depois de arquivar `evi-contact-policy` e `evi-contact-identity` (o texto acima que os trata como
"ativo"/"inexistente" está superado):

- **Política**: `contact_policy.ingest_allowed` existe e as leituras centrais (`read_timeline_since/tail`) já
  devolvem `[]` para leitura bloqueada. Como `[]` também significa "sem histórico", a tool **chama
  `contact_filesystem.reading_blocked(jid)` ANTES de qualquer leitura** para responder `policy_blocked` (com
  a explicação "para voltar, diga `volta a ler <nome>`") em vez de um falso "não há histórico". Política
  indisponível: `reading_blocked` já falha fechado.
- **Resolução só local**: `resolve_contact_for_query`/`search_contacts` hoje podem ir à Evolution e gravar
  (`ensure_contact`) quando não acham o nome. A tool usa um modo **`local_only=True`** (novo parâmetro): só a
  busca em SQL/filesystem, sem Evolution e sem escrever; nome desconhecido → "não encontrei". Vale também no
  turno agendado. Número digitado que não é de nenhum contato conhecido → "não encontrei" (sem criar contato).
- **Leitura**: `read_timeline_since` tem `limit=100` por padrão; a tool passa `limit` alto (`1_000_000`, como
  `contact_names`) para que "mostrando N de M" seja verdade. Aplica-se `narrow_matches` (pessoa antes de grupo).
- **Linhas de participante de grupo** (`[grupo] …`, gravadas na timeline direta) são **ignoradas** por
  `split_speaker` e pela busca (mesma regra de `message_timeline` e `contact_names`).
- Sem `DATABASE_URL`, `canonical_jid` é no-op: os testes unitários mockam o ambiente.
- Sem seed de timeline local no sim: `SIM-CSR-01` grava a conversa por passos de WhatsApp (webhook) com o
  relógio ajustado, e o cenário de política reutiliza o fluxo `para de ler` de `SIM-POL-01`.
