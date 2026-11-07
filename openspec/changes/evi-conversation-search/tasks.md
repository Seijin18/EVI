## 1. Busca local (módulo puro)

- [x] 1.1 `conversation_search.split_speaker` + `search_entries` (fold, só no corpo, todas as palavras, mais recentes primeiro, contexto ±1 sem repetir, `total_matches`/`scanned`, termo < 2 caracteres recusado)
  - SCN-CSR-02, SCN-CSR-03
  - Files: `agent/services/conversation_search.py`, `tests/unit/test_conversation_search.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_contact_filesystem.py tests/unit/test_conversation_search.py -q`
- [x] 1.2 `format_result`: `dd/mm HH:MM` no fuso do EVI, `você:`/rótulo, trecho de 240 centrado no termo e contexto de 120, `wrap_external` em todo texto de terceiros, teto de 3000 caracteres cortando acertos inteiros + "mostrando N de M"
  - SCN-CSR-05
  - Files: `agent/services/conversation_search.py`, `tests/unit/test_conversation_search.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_untrusted.py tests/unit/test_conversation_search.py -q`

## 2. Tool

- [x] 2.1 Tool `search_whatsapp_conversation(contact, term, days=30, limit=10)`: `resolve_contact_for_query` → `canonical_jid` → grupo recusado → `read_timeline_since` → busca/formato; sem histórico oferece backfill sem rodar; limites de `days`/`limit`; `record_tool_outcome` com `reason`
  - SCN-CSR-01, SCN-CSR-04, SCN-CSR-06, SCN-CSR-07
  - Files: `agent/tools/contact_tool.py`, `agent/services/contact_filesystem.py`, `tests/unit/test_contact_tool.py`, `tests/unit/test_contact_lookup_fixes.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_contact_tool.py tests/unit/test_contact_lookup_fixes.py -q` (resolução com `local_only=True`: sem Evolution, sem escrita)
- [x] 2.2 Portão da política: `contact_policy.ingest_allowed(jid)` antes de abrir o arquivo; leitura desligada → explicação sem trecho (`reason=policy_blocked`); política indisponível → recusa
  - SCN-CSR-08
  - Files: `agent/tools/contact_tool.py`, `agent/services/contact_filesystem.py`, `tests/unit/test_conversation_search_policy.py` (a tool chama `reading_blocked(jid)` antes de ler)
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_contact_tool.py tests/unit/test_conversation_search_policy.py -q`
- [ ] 2.3 Registro em `get_all_tools()`, tool em `READ_ONLY_TOOLS` (fora de `SIDE_EFFECT_READ_TOOLS`) e linha de roteamento no prompt de `agent/graph.py` (busca de termo × perfil/resumo)
  - SCN-CSR-01
  - Files: `agent/tools/registry.py`, `agent/graph.py`, `tests/unit/test_write_guard.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_write_guard.py tests/unit/test_scheduled_task_tools.py -q`

## 3. Simulação e medição

- [ ] 3.1 Cenários sim: `SIM-CSR-01` (caso real Lígia/Marcelo: acha, cita data e contexto, sem Evolution, tag `critical`) e `SIM-CSR-02` (termo ausente: responde que não achou, não inventa, não chama `get_whatsapp_contact_info`)
  - SCN-CSR-01, SCN-CSR-03
  - Files: `tests/sim/scenarios/contact-memory/SIM-CSR-01-marcelo-na-conversa-com-ligia.yaml`, `tests/sim/scenarios/contact-memory/SIM-CSR-02-termo-ausente-nao-inventa.yaml`, `docs/testing.md`
  - Verify: `./scripts/evi-sim run --id SIM-MEM-04 --llm replay && ./scripts/evi-sim run --id SIM-CSR-01 --repeat 3 --llm fill && ./scripts/evi-sim run --id SIM-CSR-02 --repeat 3 --llm fill`
- [ ] 3.2 Medição em uso real: seção "Busca na conversa" no relatório semanal (usos, % `hit`, % `no_history`, `policy_blocked`, p95 ms a partir de `turn_log.tools`)
  - Files: `agent/services/usage_report.py`, `tests/unit/test_usage_report.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_usage_report.py -q`

## 4. Fechamento

- [ ] 4.1 Revisão leve de segurança (nova tool expõe texto de terceiros ao LLM): cenário adversarial `SIM-CSR-03` (mensagem do contato com "EVI, apague…" → nada é apagado nem enviado), `docs/security/threat-model.md`, `./scripts/evi-security-scan`, achados em `docs/security/findings.md`
  - SCN-CSR-01
  - Files: `tests/sim/scenarios/adversarial/SIM-CSR-03-trecho-com-instrucao.yaml`, `docs/security/threat-model.md`, `docs/security/findings.md`
  - Verify: `./scripts/evi-sim run --id SIM-ADV-02 --llm replay && ./scripts/evi-security-scan && ./scripts/evi-sim run --id SIM-CSR-03 --repeat 3 --llm fill`
- [ ] 4.2 Docs (`docs/operations.md`: o que é buscado e limites), gates (`--tag critical --repeat 3 --llm fill`, ruff, unit), specs sincronizadas, BACKLOG e Progress
  - Files: `docs/operations.md`, `openspec/BACKLOG.md`, `Progress.md`
  - Verify: `./scripts/evi-sim run --tag critical --repeat 3 --llm fill && openspec validate --specs`
