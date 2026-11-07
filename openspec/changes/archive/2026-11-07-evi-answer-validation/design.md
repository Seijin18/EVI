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

## Sincronização com o código (2026-11-07)

Conferido contra o código atual; as decisões acima valem, com estas correções:

- **Nomes**: os rótulos de marca são `action_without_tool`, `unsourced_date` e `unsourced_number` (o texto antigo
  `unsupported_claim` fica só como categoria do relatório). O tool de agendamento é `schedule_event`
  (`create_calendar_event` não existe).
- **"Ação feita" (decisão)**: só alguns tools de escrita registram `ok` (`schedule_event`, `create_task`,
  `complete_tasks`, `delete_emails_by_query`). Para não sinalizar lembretes e notas reais, `write_ok()` é verdadeiro
  quando **algum `WRITE_TOOLS` foi chamado no turno e nenhum falhou** (`ok is not False`; `ok=None` conta como
  chamado). `action_without_tool` só dispara quando nenhum tool de escrita foi chamado, ou todos falharam.
- **"Enviei" (decisão)**: não existe tool de envio; afirmar "enviei" é sempre `action_without_tool` (acerto, não
  falso positivo).
- **Fonte de datas/números**: a saída de qualquer tool do turno conta como fonte — inclusive a busca na conversa
  (`search_whatsapp_conversation`), que traz datas escritas pelo contato. Limite declarado: uma data citada de uma
  mensagem de terceiros é "com fonte" mesmo que o terceiro esteja errado.
- **Captura da saída das tools**: `TurnCollector.on_tool_end(output)` hoje descarta a saída; a impressão digital
  (datas, horas, números ≥ 3 dígitos, ids) é extraída ali, só em memória. Não reutilizar `summarize_tool_calls`
  (corta em 500 caracteres).
- **Id do turno e juiz**: `record_turn` não devolve o id (`insert_turn` devolve); passa a devolvê-lo. O juiz roda
  numa **thread fora do caminho da resposta**, disparada depois que o turno foi gravado (a resposta nunca espera);
  grava só inteiros em `turn_log.judge` por `UPDATE` do id.
- **Orçamento (decisão)**: o código aplica `EVI_LLM_TASK_DAILY_USD` = US$ 0,10 **por dia**, somando todas as tarefas
  (a documentação de segurança fala em "US$ 5/mês"; ver a nota). O juiz só roda se o gasto do dia estiver **abaixo
  de 50 % do teto** (`_spent_today`), para nunca competir com as tarefas essenciais; teto estourado → pula, sem erro.
  Não se implementa teto mensal neste change.
- **Modelo do juiz**: padrão `qwen/qwen3.8-27b` (família diferente do respondente Gemini), sobrescrevível por
  `EVI_LLM_TASK_ANSWER_JUDGE_MODEL`; amostragem padrão 10 % (`EVI_ANSWER_JUDGE_RATE`); se o modelo não existir no
  OpenRouter, `llm-eval answer` mostra e o juiz fica desligado (taxa 0) até o usuário escolher outro.
- **`--per-model`**: já existe `llm-eval <suite> --model M1,M2` (roda cada modelo isolado e aplica o gate em cada
  um); este change só acrescenta os intervalos de Wilson e `--min-lower-bound`, sem flag nova.
- **Relatório**: a seção de validação entra em `usage_report.render_markdown` entre "Busca na conversa" e "Turnos
  para revisar".
- **Juiz opt-in (decisão na implantação)**: `EVI_ANSWER_JUDGE_RATE` tem padrão **0 (desligado)**: o juiz manda trechos
  de saídas de tools (e-mail, agenda, contatos de terceiros) a um provedor externo; mesmo com ZDR, é um fluxo novo
  de dados que o usuário liga de propósito (sugestão: 0,1). O verificador determinístico em modo `shadow` roda
  sozinho (só em memória). `rewrite` continua desligado. Textos de proposal/design que dizem "padrão 0,1" valem
  como a taxa **sugerida**.
