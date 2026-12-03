## 1. Rota do painel

- [x] 1.1 `verify_painel_key` (404 sem `EVI_PAINEL_KEY`, 401 com chave errada) e `painel_facts()` com `perfil` saneado e `numero` mascarado; rota `GET /painel/whatsapp/pending` com as duas chaves e linha em `api_tools.jsonl`
  - SCN-ISO-09, SCN-ISO-10
  - Files: `agent/auth.py`, `agent/main.py`, `agent/services/whatsapp_facts.py`, `tests/unit/test_whatsapp_isolation.py`, `tests/unit/test_auth_required.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_whatsapp_isolation.py tests/unit/test_auth_required.py -q`

- [x] 1.2 Painel em `painel/` (merge do histórico) lendo `EVI_PAINEL_KEY` e mostrando `~Nome` marcado; cai em `/whatsapp/pending` se a rota não existir
  - Files: `painel/painel/evi.py`, `painel/painel/templates/bloco_hoje.html`, `painel/tests/test_perfil.py`, `painel/tests/falsos/evi_falsa.py`, `.env.example`
  - Verify: `cd painel && .venv/Scripts/python -m pytest -q`

## 2. Segurança e fechamento

- [x] 2.1 Revisão leve: §16 no modelo de ameaças, `./scripts/evi-security-scan --ci`, achados em `findings.md`; regras de negação no orquestrador
  - Files: `docs/security/threat-model.md`, `docs/security/findings.md`
  - Verify: `./scripts/evi-security-scan --ci` sem FAIL novo
