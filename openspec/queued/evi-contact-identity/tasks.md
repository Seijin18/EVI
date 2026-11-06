## 1. Identidade do telefone

- [ ] 1.1 `phone_identity.normalize_phone` (BR 9º dígito, DDI, tronco, validação) + tabela de DDDs/DDIs
  - SCN-CID-01, SCN-CID-02
  - Files: `agent/services/phone_identity.py`, `tests/unit/test_phone_identity.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_phone_identity.py -q`

## 2. Esquema e migração

- [ ] 2.1 Colunas `kind`, `phone_e164`, `name_norm` + índice único parcial; upsert preenche os três
  - SCN-CID-03
  - Files: `agent/db.py`, `agent/services/contact_registry.py`, `tests/unit/test_db.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_db.py tests/unit/test_contact_registry.py -q`
- [ ] 2.2 Migração idempotente (classifica, calcula, limpa `phone`/`display_name` de grupo) + `scripts/evi-contacts audit`
  - SCN-CID-04
  - Files: `agent/db.py`, `scripts/evi-contacts`, `tests/unit/test_contact_identity_migration.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_contact_identity_migration.py -q`

## 3. Busca e fusão

- [ ] 3.1 Busca em SQL (nome normalizado, apelido, telefone); pessoa antes de grupo; `set_whatsapp_contact_name` recusa grupo
  - SCN-CID-05, SCN-CID-06
  - Files: `agent/services/contact_registry.py`, `agent/services/contact_filesystem.py`, `agent/tools/contact_tool.py`, `tests/unit/test_contact_tool.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_contact_tool.py tests/unit/test_contact_lookup_fixes.py -q`
- [ ] 3.2 Duplicados: detecção por `phone_e164`, `/contatos duplicados`, fusão confirmada com "sim"
  - SCN-CID-07
  - Files: `agent/services/contact_identity.py`, `agent/services/chat_commands.py`, `agent/services/telegram_handler.py`, `tests/unit/test_contact_identity.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_contact_identity.py -q`

## 4. Fechamento

- [ ] 4.1 Cenário sim "Lígia" (pessoa + 3 grupos homônimos) e gate crítico
  - SCN-CID-05
  - Files: `tests/sim/scenarios/SIM-CID-01.yaml`, `docs/testing.md`
  - Verify: `./scripts/evi-sim run --tag critical --llm replay`
- [ ] 4.2 Docs (`docs/operations.md`), roadmap/BACKLOG e specs sincronizadas
  - Files: `docs/operations.md`, `openspec/BACKLOG.md`, `Progress.md`
  - Verify: `openspec validate --specs`
