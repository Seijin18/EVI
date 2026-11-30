## 1. Rota

- [x] 1.1 `services/external_notify.py`: validação de `source`/`text`, limite por origem (janela deslizante de 60 min, lock), formato `🔔 <source>`, envio via `send_telegram_message` sem `parse_mode`, linha em `notify.jsonl` sem o texto
  - SCN-NOTIFY-01, SCN-NOTIFY-03, SCN-NOTIFY-04
  - Files: `agent/services/external_notify.py`, `tests/unit/test_external_notify.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_external_notify.py -q`

- [x] 1.2 `POST /notify` em `main.py` com `verify_api_key`, modelo Pydantic (422) e mapeamento de motivo → 200/429/502/503; `EVI_NOTIFY_RATE_PER_HOUR` no `.env.example`
  - SCN-NOTIFY-01, SCN-NOTIFY-02, SCN-NOTIFY-03
  - Files: `agent/main.py`, `tests/unit/test_external_notify.py`, `tests/unit/test_auth_required.py`, `.env.example`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_external_notify.py tests/unit/test_auth_required.py tests/unit/test_main_auth.py -q`

## 2. Segurança e fechamento

- [x] 2.1 Revisão leve: §14 no modelo de ameaças (nova rota de escrita para o usuário), `./scripts/evi-security-scan`, achados em `findings.md`
  - Files: `docs/security/threat-model.md`, `docs/security/findings.md`
  - Verify: `./scripts/evi-security-scan` sem FAIL novo

- [x] 2.2 Gates completos: suíte unitária inteira, ruff e smoke offline sem regressão
  - Files: —
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit -q` e `ruff check agent/ --select E,W,F --ignore E501` e `./scripts/evi-test smoke`

- [x] 2.3 Sincronizar a spec `agent-api` com o as-built, BACKLOG (#80) e Progress; arquivar
  - Files: `openspec/specs/agent-api/spec.md`, `openspec/BACKLOG.md`, `Progress.md`
  - Verify: `openspec validate --specs`
