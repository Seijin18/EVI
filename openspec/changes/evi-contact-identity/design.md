## Decisões

1. **Normalização do telefone (`phone_identity.py`)**: `normalize_phone(raw, default_country="55") ->
   PhoneInfo(e164, valid, reason)`. Passos: só dígitos; remove `00`/`0` de tronco; sem DDI e com 10–11
   dígitos → prefixa o país padrão; `55` + DDD(2) + 8 dígitos começando em 6–9 → insere o `9` (forma
   canônica com nono dígito); `55` + DDD + 9 dígitos começando em 9 → mantém. Inválido: < 8 ou > 15
   dígitos, DDD brasileiro inexistente (lista fixa), DDI desconhecido. Sem `phonenumbers` (peso e
   dependência para uma regra pequena); a tabela de DDIs/DDDs fica em dados no módulo e é testada.
2. **Chave de identidade**: `phone_e164` único (índice parcial `WHERE kind='person' AND phone_e164 IS NOT
   NULL`). O JID continua a chave primária (a Evolution identifica por ele); o `phone_e164` liga JIDs
   equivalentes (variante do 9º dígito). `@lid` continua resolvido por `contact_identity.canonical_jid`.
3. **Busca em SQL**: `name_norm` guarda `unaccent(lower(display_name || aliases || whatsapp_label))`
   calculado em Python (a extensão `unaccent` exigiria superusuário); consulta `LIKE` + índice
   `pg_trgm` só se a medição pedir (1584 linhas cabem num seq scan < 5 ms).
4. **Grupo ≠ pessoa**: `kind` vem do sufixo no upsert e nunca muda por nome. `set_whatsapp_contact_name`
   recusa JID de grupo. A migração remove `display_name` de grupo preservando `whatsapp_label`.
5. **Fusão**: sempre com confirmação; move timeline/perfil do JID duplicado para o canônico
   (`merge_timelines`), repassa `pending_commitments.source_chat` e `wa_conversation_state`, e guarda o
   JID antigo como alias para a busca continuar achando.
6. **Janela**: o cache de `collect_known_contacts` deixa de ser necessário; se ainda for usado por
   `list_whatsapp_contacts`, vira leitura da tabela.

## Sincronização com o código (2026-11-07)

Conferido contra o código depois de arquivar `evi-contact-policy`; as decisões acima valem, com:

- **Uma só função de tipo**: `phone_identity.jid_kind(jid)` (`person` | `group` | `lid` | `other`, por sufixo;
  `newsletter` → `other`) é usada pelo upsert de `whatsapp_contacts` e por `contact_policy._kind`
  (`person`/`lid`/`other` → `'direct'`, `group` → `'group'`: o CHECK da política não muda). Não há duas fontes.
- `phone_identity.normalize_phone` **substitui** `contact_policy._number_jids` (variantes do 9º dígito).
- **Duplicado = marca na linha, sem tabela nova**: um upsert cujo `phone_e164` já existe em outro JID cria a
  linha com `phone_e164 = NULL` e `dup_of = <jid existente>` (coluna nova). `/contatos duplicados` e
  `evi-contacts audit` listam as linhas com `dup_of`. O índice único parcial nunca é violado.
- **Fusão pelo mecanismo da política**: a confirmação reutiliza `PendingPolicyChange` (nova ação
  `merge_contacts`, botões `p1:y/p1:n`, uso único, ligada ao chat e ao usuário) e a lista numerada
  (`answer_choice`); **não** há "sim" textual. A fusão junta as linhas de `contact_policy` pela regra de
  `merge_alias` (mais restritivo vence; `purged_at` = o mais recente), move timeline/estado/compromissos e
  guarda o JID descartado como alias.
- **Busca única**: `contact_registry.search_db_contacts`, `contact_filesystem.search_contacts` e
  `contact_policy.resolve_target` passam a usar a mesma consulta SQL (pessoa antes de grupo); nenhuma das
  três mantém varredura própria em Python.
- Contato com `purged_at` continua em `whatsapp_contacts` (o purge não o apaga): participa da busca e da
  fusão, mas a política segue bloqueando a leitura.
- `kind`/`phone_e164`/`name_norm`/`dup_of` entram em `upsert_whatsapp_contact` (db.py), que hoje não os recebe.
- `collect_known_contacts` continua sendo o ponto de leitura (já em lote); só passa a ler as colunas novas.
- **Caches por processo**: o EVI roda com um único worker uvicorn (ver `agent/Dockerfile`). Os caches em memória
  (política `contact_policy._cache`, alias `contact_identity._map_cache`) são invalidados na própria fusão; em
  processos extras o TTL de 60 s é o limite de defasagem (falha de banco: 5 s).
- **Fusão e disco**: a parte de diretório (idempotente) roda **antes** da transação SQL — falha ali aborta sem
  tocar no banco; depois do SQL o diretório do descartado é renomeado para `<dir>.merged-<ts>`, backup
  transitório que o **purge também remove**. `canonical_jid` segue até 3 saltos (guarda de ciclo) e lê a tabela de
  alias inteira por TTL (uma consulta). JID que já é alias de outro não recria linha em `whatsapp_contacts`.
