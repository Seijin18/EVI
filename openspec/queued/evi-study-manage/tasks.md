## 1. Base

- [ ] 1.1 Coluna `study_sessions.origin` (`csv` | `manual`, padrão `csv`); `plan_import` passa a respeitar marcadores `sem_aula` manuais das disciplinas do arquivo (entram no índice de `sem_aula`, nunca vão para `plan.remove`)
  - SCN-STUDYM-05
  - Files: `agent/db.py`, `agent/services/study.py`, `tests/unit/test_study.py`, `tests/unit/test_db.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_study.py tests/unit/test_db.py -q` (e `test_db.py` com Postgres efêmero: `DATABASE_URL=… EVI_TEST_EPHEMERAL_DB=1`, lição de 2026-11-07) e `./scripts/evi-sim run --tag study --llm replay` (SIM-STUDY-01/02 sem regressão)

- [ ] 1.2 `study.remove`: teto de 40 chaves por toque (também no fluxo do `.csv`, "restam N") e `mark_sem_aula` (grava o marcador manual antes de reconferir e cancelar as aulas; ↩ não grava nada)
  - SCN-STUDYM-05, SCN-STUDYM-06
  - Files: `agent/services/study.py`, `tests/unit/test_study.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_study.py -q` e `./scripts/evi-sim run --tag study --repeat 3 --llm fill` (0 chamadas de LLM)

- [ ] 1.3 Simulador: `{D±N}` também em passos `telegram` de texto (hoje só no conteúdo de `telegram_document`), para comandos com data
  - Files: `agent/testing/sim/runner.py`, `tests/unit/test_sim_runner_days.py`, `docs/testing.md`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_sim_runner_days.py tests/unit/test_sim_schema.py -q`

- [ ] 1.4 `study_manage.py`: gramática do `/grade …` (palavras reservadas, `dd/mm[/aaaa]`, `pag N`, teto de 200 caracteres) e resolução estrita da disciplina (exata dobrada → prefixo de todas as palavras → 1 escolhe, 2–5 lista com o comando de cada, > 5 pede mais letras, 0 diz que não achou)
  - SCN-STUDYM-07
  - Files: `agent/services/study_manage.py`, `tests/unit/test_study_manage.py`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_study_manage.py -q`

## 2. Comandos

- [ ] 2.1 `/grade` (visão por disciplina; ajuda no rodapé; sem grade = ajuda atual) e `/grade <disciplina> [pag N]` (15 por página, abre na próxima data); roteamento em `try_policy_command`; `/ajuda`
  - SCN-STUDYM-01, SCN-STUDYM-02
  - Files: `agent/services/study_manage.py`, `agent/services/chat_commands.py`, `agent/services/help_text.py`, `tests/unit/test_study_manage.py`, `tests/sim/scenarios/study/SIM-STUDYM-01-visao-e-lista.yaml`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_study_manage.py tests/unit/test_chat_commands.py -q` e `./scripts/evi-sim run --id SIM-STUDYM-01 --repeat 3 --llm fill`

- [ ] 2.2 `/grade publicar [disciplina]` (nova `study_publish` com os rascunhos órfãos; recusa sem agenda válida, sem criar pergunta) e `/grade descartar rascunhos [disciplina]` (só rascunhos sem `event_id`, via `study_remove`, 🗑 Descartar rascunhos / ↩ Manter, sem Google); cada comando invalida as perguntas abertas do mesmo tipo
  - SCN-STUDYM-03, SCN-STUDYM-08
  - Files: `agent/services/study_manage.py`, `tests/unit/test_study_manage.py`, `tests/unit/test_telegram_handler.py`, `tests/sim/scenarios/study/SIM-STUDYM-02-publicar-e-descartar-rascunhos.yaml`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_study_manage.py tests/unit/test_telegram_handler.py -q` e `./scripts/evi-sim run --id SIM-STUDYM-02 --repeat 3 --llm fill`

- [ ] 2.3 `/grade apagar <disciplina> [dd/mm]` e `/grade sem aula <disciplina> <dd/mm>`: pergunta `study_remove` separando Google × só local × lembretes, ≤ 10 linhas listadas, botões 🗑 Apagar da agenda / ↩ Manter (nunca ✅); só `event_id` próprio; outra disciplina intocada
  - SCN-STUDYM-04, SCN-STUDYM-05, SCN-STUDYM-06
  - Files: `agent/services/study_manage.py`, `tests/unit/test_study_manage.py`, `tests/unit/test_telegram_handler.py`, `tests/sim/scenarios/study/SIM-STUDYM-03-apagar-disciplina.yaml`, `tests/sim/scenarios/study/SIM-STUDYM-04-sem-aula-e-reimport.yaml`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit/test_study_manage.py tests/unit/test_telegram_handler.py -q` e `./scripts/evi-sim run --tag study --repeat 3 --llm fill`

## 3. Fechamento

- [ ] 3.1 Revisão leve de segurança (nova superfície de escrita: apagar eventos e disciplina por comando): atualizar §13 do threat model (comandos de gestão, teto em `remove`, marcador manual, invalidação por tipo) e registrar achados a partir de F61
  - SCN-STUDYM-04, SCN-STUDYM-07
  - Files: `docs/security/threat-model.md`, `docs/security/findings.md`
  - Verify: `./scripts/evi-security-scan`

- [ ] 3.2 Docs (runbook "Estudos" em `docs/operations.md`, README) + BACKLOG (#79 Done), Progress, roadmap; gates
  - SCN-STUDYM-01
  - Files: `docs/operations.md`, `README.md`, `openspec/BACKLOG.md`, `Progress.md`, `openspec/specs/roadmap.md`
  - Verify: `PYTHONPATH=agent python3 -m pytest tests/unit -q`, `./scripts/evi-test smoke`, `./scripts/evi-sim run --tag critical --repeat 3 --llm fill`, `./scripts/evi-sim run --tag study --llm replay`, `openspec validate --specs`, `ruff check agent/ --select E,W,F --ignore E501`
