## Context

`TurnCollector` (turn_log.py) registra por tool só `name/ok/reason/ms` (sem saída). `record_turn` grava
`reply_text`. `usage_signals` marca `tool_failed/cant_do/rephrase/correction` por turno; o relatório semanal
(`/jobs/usage-report`) lê `turn_log`. Escritas passam por `@guarded_write` (`WRITE_TOOLS`). Sem
verificação da resposta contra as saídas das tools.

## Decisions

1. **Evidência por impressão digital, não por texto.** `on_tool_end` extrai da saída da tool (truncada)
   o conjunto de datas ISO/dd-mm, horas HH:MM, números e ids e guarda só esse conjunto (em memória, no
   coletor); nada de saída de tool vai para o banco.
2. **Verificador determinístico** (`answer_validation.check(reply, tools, today)`): (a) *ação sem prova* —
   verbos de ação no pretérito em 1ª pessoa ("criei", "agendei", "enviei", "apaguei", "marquei",
   "movi", "adiei") exigem ≥ 1 tool de `WRITE_TOOLS` com `ok=true` no turno; (b) *dado sem fonte* —
   data, hora ou número com ≥ 3 dígitos na resposta que não aparece nas impressões das tools nem no
   texto do usuário nem na âncora "hoje/amanhã". Resultado `[{kind: "action_without_tool"|"unsourced_date"|"unsourced_number"}]`
   (sem trechos). Falsos positivos esperados (ex.: cálculo "daqui a 3 dias") são medidos, não escondidos.
3. **Modos**: `shadow` grava `turn_log.validation` e conta no relatório; `rewrite` substitui a resposta por uma
   mensagem corretiva curta e determinística ("Não consegui confirmar que X foi feito: <tool> não retornou
   sucesso") só para `action_without_tool`; `unsourced_*` nunca reescrevem (só marcam). Padrão `shadow`.
   Falha do verificador nunca afeta a resposta (soft-fail).
4. **Juiz amostral**: roda em thread depois do envio, com probabilidade `EVI_ANSWER_JUDGE_RATE` (padrão 0,1),
   nunca em turnos de teste, agendados ou encaminhados. Tarefa `ANSWER_JUDGE` (OpenRouter ZDR, teto
   diário existente, falha fechada), modelo de **família diferente da do respondente** (padrão
   `qwen/qwen3.8-27b`; configurável por `EVI_LLM_TASK_ANSWER_JUDGE_MODEL`). Entrada: pergunta do usuário,
   resposta, saídas das tools (cada uma `wrap_external`, truncadas em 4 k). Saída
   `{groundedness, correctness, completeness, clarity}` inteiros 1–5, sem texto livre (o texto livre pode
   carregar dados pessoais). Guarda só os inteiros em `turn_log.judge` (JSONB).
5. **Avaliações**: `stats.wilson(k, n)` (95 %) impresso junto da acurácia; gate novo
   `--min-lower-bound` (opcional); `--per-model` roda cada modelo isolado e exige o limiar em todos.
   `llm-eval label-sheet <kind> --n 40` gera uma planilha CSV **sem** o rótulo esperado (casos reais ou
   sintéticos, embaralhados); `llm-eval kappa <kind> --sheet f.csv` calcula o κ de Cohen contra o dataset.
   O cache de `llm-eval` (change `evi-test-llm-budget`) continua valendo.
6. **Migração**: só `ADD COLUMN IF NOT EXISTS validation JSONB, judge JSONB` em `turn_log`.

## Risks

- Falso positivo do verificador (cálculo de datas, números formatados): por isso começa em sombra e
  só liga o `rewrite` com taxa medida; `unsourced_*` nunca reescrevem.
- Privacidade: a saída das tools vai ao OpenRouter ZDR só nos ~10 % amostrados, com `wrap_external`, e
  nada além de inteiros é guardado.
- Viés do juiz: família diferente do respondente; o juiz só vê a evidência; calibrado por
  `llm-eval answer` (respostas boas vs. inventadas).

## Out of scope

Ver proposta.
