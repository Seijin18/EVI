## 1. Fatos e entrega

- [x] 1.1 E6: `reply_debts._contact_name` passa o rótulo por `sanitize_contact_name` (vale para a tool, o briefing e a rota nova)
  - SCN-ISO-01
  - Files: `agent/services/reply_debts.py`, `tests/unit/test_whatsapp_isolation.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_whatsapp_isolation.py tests/unit/test_reply_debts.py -q`

- [x] 1.2 `services/whatsapp_facts.py`: `pending_facts()` (ref HMAC, `contato` só com `display_name`, `ha_horas`, `total`, `sem_nome`) e `resolve_ref()` contra as pendências atuais
  - SCN-ISO-02, SCN-ISO-02b
  - Files: `agent/services/whatsapp_facts.py`, `tests/unit/test_whatsapp_isolation.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_whatsapp_isolation.py -q`

- [x] 1.3 `services/whatsapp_delivery.py`: resolver por ref ou nome (409 ambíguo, 404, 422 grupo, 403/503 política), formatar, enviar como texto ou `.txt`, modo `resumo`, limite `whatsapp-entrega`, recibo sem conteúdo
  - SCN-ISO-03, SCN-ISO-04, SCN-ISO-05
  - Files: `agent/services/whatsapp_delivery.py`, `agent/services/external_notify.py`, `tests/unit/test_whatsapp_isolation.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_whatsapp_isolation.py tests/unit/test_external_notify.py -q`

- [x] 1.4 Rotas `GET /whatsapp/pending` e `POST /whatsapp/deliver` em `main.py`, com `verify_api_key` e modelo Pydantic (422)
  - SCN-ISO-06
  - Files: `agent/main.py`, `tests/unit/test_whatsapp_isolation.py`, `tests/unit/test_auth_required.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_whatsapp_isolation.py tests/unit/test_auth_required.py -q`

## 2. `/run-task`

- [x] 2.1 E2: 500 com mensagem fixa e `logger.exception`
  - SCN-ISO-07
  - Files: `agent/main.py`, `tests/unit/test_whatsapp_isolation.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_whatsapp_isolation.py -q`

- [x] 2.2 E3: `services/api_audit.py` grava em `api_tools.jsonl` uma linha por chamada de `/run-task` e das rotas novas, sem valores
  - SCN-ISO-08
  - Files: `agent/services/api_audit.py`, `agent/main.py`, `tests/unit/test_whatsapp_isolation.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_whatsapp_isolation.py -q`

## 3. Segurança e fechamento

- [x] 3.1 Revisão leve: §15 no modelo de ameaças (rotas de leitura e entrega), `./scripts/evi-security-scan`, achados (E2, E3, E6) em `findings.md`
  - Files: `docs/security/threat-model.md`, `docs/security/findings.md`
  - Verify: `./scripts/evi-security-scan` sem FAIL novo

- [x] 3.2 Gates completos: suíte unitária inteira, ruff, smoke offline sem regressão
  - Files: —
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit -q` e `ruff check agent/ --select E,W,F --ignore E501` e `./scripts/evi-test smoke`

- [x] 3.3 Sincronizar as specs `agent-api` e `messaging-whatsapp` com o as-built, BACKLOG (#81) e Progress; arquivar
  - Files: `openspec/specs/agent-api/spec.md`, `openspec/specs/messaging-whatsapp/spec.md`, `openspec/BACKLOG.md`, `Progress.md`
  - Verify: `openspec validate --specs`
