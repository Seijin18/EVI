## 1. Verificador de resposta

- [x] 1.1 `TurnCollector.on_tool_end` guarda a impressão digital da saída de cada tool (datas, horas, números ≥ 3 dígitos, ids), só em memória; `collector.evidence()` e `collector.write_ok()`
  - SCN-VAL-01
  - Files: `agent/services/turn_log.py`, `tests/unit/test_turn_log.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_turn_log.py -q`

- [x] 1.2 `answer_validation.check` (ação sem tool de escrita ok; data/hora/número sem fonte) + colunas `turn_log.validation`/`judge` + gancho pós-resposta em `_chat_impl` no modo `shadow`; flag `EVI_ANSWER_VALIDATION`; soft-fail
  - SCN-VAL-01, SCN-VAL-02, SCN-VAL-03
  - Files: `agent/services/answer_validation.py`, `agent/services/turn_log.py`, `agent/main.py`, `agent/db.py`, `tests/unit/test_answer_validation.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_answer_validation.py tests/unit/test_chat_invoke.py tests/unit/test_db.py -q`

- [ ] 1.3 Modo `rewrite` (padrão desligado): `action_without_tool` troca a resposta por mensagem corretiva determinística; `unsourced_*` só marcam; cenários de simulação com cassete
  - SCN-VAL-04
  - Files: `agent/services/answer_validation.py`, `agent/main.py`, `tests/unit/test_answer_validation.py`, `tests/sim/scenarios/validation/`, `tests/sim/cassettes/`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_answer_validation.py -q` e `./scripts/evi-sim run --tag validation --repeat 3 --llm fill`

## 2. Rigor das avaliações

- [ ] 2.1 `testing/llm_eval/stats.py` (Wilson 95 %), saída com intervalo em `debt`/`task`/`promise`, gate `--min-lower-bound` (o isolamento por modelo já existe em `--model`)
  - SCN-VAL-05
  - Files: `agent/testing/llm_eval/stats.py`, `agent/testing/llm_eval/debt.py`, `agent/testing/llm_eval/task.py`, `agent/testing/llm_eval/promise.py`, `tests/unit/test_llm_eval.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_llm_eval.py -q` e `./scripts/evi-test llm-eval debt --model <M1,M2>`

- [ ] 2.2 `llm-eval label-sheet` (CSV cego, embaralhado) e `llm-eval kappa` (κ de Cohen contra o dataset); `docs/testing.md`
  - SCN-VAL-06
  - Files: `agent/testing/llm_eval/agreement.py`, `agent/testing/cli.py`, `tests/unit/test_llm_eval.py`, `docs/testing.md`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_llm_eval.py -q`

## 3. Juiz amostral das respostas

- [ ] 3.1 Tarefa `ANSWER_JUDGE` (família ≠ respondente), `answer_judge.py` (entrada com `wrap_external`, notas 1–5), amostragem `EVI_ANSWER_JUDGE_RATE` em thread depois do envio, grava só inteiros em `turn_log.judge`; nunca em teste/agendado/encaminhado
  - SCN-VAL-07
  - Files: `agent/services/answer_judge.py`, `agent/services/llm_structured.py`, `agent/main.py`, `agent/db.py`, `tests/unit/test_answer_judge.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_answer_judge.py tests/unit/test_llm_structured.py -q`

- [ ] 3.2 `llm-eval answer`: respostas boas vs. com dado inventado / ação não feita (≥ 24 casos); o juiz precisa separá-las
  - SCN-VAL-07
  - Files: `agent/testing/llm_eval/answer.py`, `agent/testing/cli.py`, `tests/eval/answer_cases.yaml`, `tests/unit/test_llm_eval.py`
  - Verify: `./scripts/evi-test llm-eval answer --model <M1,M2>`

- [ ] 3.3 Relatório semanal: taxa de `unsupported_claim` por tipo, notas do juiz (média e % < 4), reações 👍/👎; `docs/operations.md`
  - SCN-VAL-08
  - Files: `agent/services/usage_report.py`, `agent/db.py`, `tests/unit/test_usage_report.py`, `docs/operations.md`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_usage_report.py -q`

## 4. Segurança e fechamento

- [ ] 4.1 Revisão leve de segurança (nova saída de tool → LLM, dados do usuário): `docs/security/threat-model.md`, `./scripts/evi-security-scan --ci`, `docs/security/findings.md`
  - Files: `docs/security/threat-model.md`, `docs/security/findings.md`
  - Verify: `./scripts/evi-security-scan --ci`

- [ ] 4.2 Deploy (recriar `agent-api`), gates e BACKLOG/Progress/roadmap; registrar no BACKLOG a janela de validação e a decisão de ligar o `rewrite`
  - Files: `openspec/BACKLOG.md`, `Progress.md`, `openspec/specs/roadmap.md`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit -q`, `./scripts/evi-test smoke`, `openspec validate --specs`, `ruff check agent/ --select E,W,F --ignore E501`
