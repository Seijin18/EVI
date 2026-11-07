## Why

Em 29/10 o usuário perguntou pelo Telegram "tem algo sobre o Marcelo na conversa com a Lígia?" e o EVI
não respondeu: nenhuma tool busca um termo **dentro** da conversa de um contato.
`get_whatsapp_contact_info` só devolve perfil e timeline resumida (e dispara backfill de 7 dias quando a
timeline está vazia). A timeline local por contato (`data/contact_memory/contacts/<jid>/timeline.jsonl`,
~7,9 mil mensagens em 51 contatos) já tem os dois lados da conversa. Falta só procurar nela.
Prioridade: ações de produtividade sobre WhatsApp (`openspec/config.yaml`); 0 chamadas de LLM novas.

## What Changes

- Nova tool LangGraph **somente leitura** `search_whatsapp_conversation(contact, term, days=30, limit=10)`
  sobre a timeline **local**: sem Evolution, sem LLM, sem gravar nada.
- O contato é resolvido por `resolve_contact_for_query` (sem acento, pessoa antes de grupo) e passa por
  `canonical_jid` (`@lid` e telefone compartilham a mesma timeline).
- Busca do termo sem acento e sem caixa (`evolution_discovery.fold`), só no texto da mensagem (nunca no
  prefixo `[eu]`/`[Nome]` que marca quem falou).
- Resposta: trechos curtos com data/hora, quem falou (você/contato) e 1 mensagem de contexto antes e
  depois; texto de terceiros delimitado com `wrap_external`; teto de tamanho com "mostrando N de M".
- Respeita `contact_policy` (de `evi-contact-policy`): leitura desligada → explica, nunca devolve trecho.
- Sem timeline → diz que não há histórico local e **oferece** o backfill; não roda sozinho.
- Registro em `agent/tools/registry.py`; resultado de cada busca vai ao `turn_log` (`reason`) e ao
  relatório semanal.

## Impact

Novo: `agent/services/conversation_search.py`. Alterado: `agent/tools/contact_tool.py`,
`agent/tools/registry.py`, `agent/graph.py` (prompt), `agent/services/usage_report.py`. Specs:
`data-long-memory`. Sem container novo; **sem LLM** na tool.

## Ordem

Depois de `evi-contact-policy` (ativo; fornece `contact_policy.ingest_allowed`) e de `evi-contact-identity`
(melhora a resolução de contato que esta tool reaproveita). Funciona sem o segundo; não funciona sem o primeiro.

## Validação em uso real

Janela de 7 dias, medida no `turn_log` (`reason` da tool) e no relatório semanal (`/jobs/usage-report`):
≥ 1 uso real da tool; ≥ 60 % das buscas com resultado (`reason=hit`); 0 turnos em que o usuário pede
"procura na conversa com X" e o agente responde que não consegue (`cant_do`); p95 da tool < 300 ms;
0 trecho devolvido de contato com leitura desligada.

## Out of scope

- Busca semântica / embeddings (Qdrant) sobre conversas.
- Mensagens de grupo (a timeline só guarda chat direto; grupos ficam fora por padrão na política).
- Mídia, áudio e anexos (só o texto já guardado na timeline).
- Consulta ao vivo na Evolution (`findMessages`) ou backfill automático.
- Busca em todos os contatos de uma vez ("quem falou de X?") — change à parte se aparecer como lacuna.
