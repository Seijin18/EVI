## 1. Identidade do telefone

- [x] 1.1 `phone_identity.normalize_phone` e `jid_kind` (BR 9º dígito, DDI, tronco, validação, DDDs/DDIs); `contact_policy` passa a usar `jid_kind`/`normalize_phone` no lugar de `_kind`/`_number_jids`
  - SCN-CID-01, SCN-CID-02
  - Files: `agent/services/phone_identity.py`, `agent/services/contact_policy.py`, `tests/unit/test_phone_identity.py`, `tests/unit/test_contact_policy.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_phone_identity.py tests/unit/test_contact_policy.py tests/unit/test_policy_commands.py -q`

## 2. Esquema e migração

- [x] 2.1 Colunas `kind`, `phone_e164`, `name_norm`, `dup_of` + índice único parcial; `upsert_whatsapp_contact` preenche e marca duplicado
  - SCN-CID-03
  - Files: `agent/db.py`, `agent/services/contact_registry.py`, `tests/unit/test_db.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_db.py tests/unit/test_contact_registry.py -q`
- [x] 2.2 Migração idempotente (classifica `kind`, calcula `phone_e164` e `name_norm`, limpa `phone`/`display_name` de grupo; quando duas linhas disputam o mesmo número, **fica canônica a de `name_source='user'`**, a outra vira `dup_of`) + `scripts/evi-contacts audit`
  - SCN-CID-04
  - Files: `agent/db.py`, `scripts/evi-contacts`, `tests/unit/test_contact_identity_migration.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_contact_identity_migration.py -q`

## 3. Busca e fusão

- [x] 3.1 Busca única em SQL (nome normalizado, apelido, telefone; pessoa antes de grupo) usada também por `contact_policy.resolve_target`; `set_whatsapp_contact_name` recusa grupo
  - SCN-CID-05, SCN-CID-06
  - Files: `agent/services/contact_registry.py`, `agent/services/contact_filesystem.py`, `agent/services/contact_policy.py`, `agent/tools/contact_tool.py`, `tests/unit/test_contact_tool.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_contact_tool.py tests/unit/test_contact_lookup_fixes.py -q`
- [ ] 3.2 Duplicados (`dup_of`): `/contatos duplicados`, escolha numerada e fusão confirmada pelo botão `p1:` (ação `merge_contacts`), política mais restritiva vence
  - SCN-CID-07
  - Files: `agent/services/contact_identity.py`, `agent/services/contact_policy.py`, `agent/services/chat_commands.py`, `agent/services/telegram_handler.py`, `tests/unit/test_contact_identity.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_contact_identity.py -q`

## 4. Fechamento

- [ ] 4.1 Cenário sim "Lígia" (pessoa + 3 grupos homônimos) e gate crítico
  - SCN-CID-05
  - Files: `tests/sim/scenarios/contact-identity/SIM-CID-01-ligia-pessoa-e-grupos.yaml`, `docs/testing.md`
  - Verify: `./scripts/evi-sim run --tag critical --repeat 3 --llm fill` e `./scripts/evi-sim run --tag critical --llm replay`
- [ ] 4.2 Docs (`docs/operations.md`), roadmap/BACKLOG e specs sincronizadas
  - Files: `docs/operations.md`, `openspec/BACKLOG.md`, `Progress.md`
  - Verify: `openspec validate --specs`
