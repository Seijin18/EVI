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
