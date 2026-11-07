## Why

A revisão do artigo "Beyond Retrieval: Bidirectional Neuro-Symbolic Validation for Reliable Graph-RAG"
(Araújo & Vega-Oliveros, KDMiLe 2025; resumo e ideias futuras no `openspec/specs/roadmap.md`,
seção "Futuro") mostrou três lacunas no EVI, apesar de a base já seguir o mesmo princípio (regra
determinística primeiro, LLM só no ambíguo, falha segura):

1. **Ninguém confere a resposta final do chat contra o que as tools devolveram.** Só há uma regra no
   prompt ("não invente datas"). Uma resposta pode dizer "agendei" sem tool de escrita bem-sucedida,
   ou citar uma data que nenhuma tool trouxe.
2. **As avaliações têm n ≈ 30 e um único anotador.** "100 %" em 28 casos é compatível com até ~10 % de
   erro real (regra dos três); o artigo faz a mesma ressalva sobre os próprios 57 casos.
3. **A qualidade do chat só é medida por 👍/👎 e sinais implícitos**, que dependem do volume de uso.

Prioridade: confiabilidade percebida (`docs/product-review-2026-10-18.md`, Poke: precisão define a
confiança). Custo de LLM ≈ 0 no verificador e ≈ 20 chamadas/semana no juiz amostral.

## What Changes

- **Verificador de resposta (modo sombra)**: depois da resposta, checagem determinística de (a) afirmação
  de ação sem tool de escrita bem-sucedida no turno e (b) datas/horas/números da resposta ausentes dos
  resultados das tools e da âncora "hoje". Só grava tipos (`turn_log.validation`), nunca o texto.
  `EVI_ANSWER_VALIDATION=shadow|rewrite|off` (padrão `shadow`). O modo `rewrite` (reescrita corretiva)
  existe mas fica desligado até a taxa de falso positivo medida ser ≤ 5 %.
- **Rigor das avaliações**: intervalo de confiança de Wilson e gate no limite inferior; execução por
  modelo (`--per-model`); folha de rotulagem cega e κ de Cohen entre o dataset e os rótulos do usuário.
- **Juiz amostral das respostas do chat**: LLM de **outra família** que o respondente (Gemini), nota 1–5
  em fundamentação, correção, completude e clareza, só contra a evidência das tools; ~10 % dos turnos
  reais, em segundo plano; guarda só as notas; entra no relatório semanal ao lado das reações.
- Flags `EVI_ANSWER_VALIDATION`, `EVI_ANSWER_JUDGE_RATE`; tarefa `ANSWER_JUDGE` em `llm_structured`.

## Impact

Alterado: `agent/services/turn_log.py`, novos `answer_validation.py` e `answer_judge.py`,
`agent/main.py` (gancho pós-resposta), `agent/db.py` (colunas `validation`, `judge` em `turn_log`),
`agent/services/usage_report.py`, `agent/services/llm_structured.py`, `agent/testing/llm_eval/*`,
testes e simulação. Specs: `agent-api`, `testing`. Sem container novo. Nova superfície de LLM
(saída de tools com dados do usuário → OpenRouter ZDR): revisão leve de segurança.

## Validação em uso real

Janela de 14 dias após ligar: taxa de `action_without_tool/unsourced_*` medida em modo sombra e revisada à mão em
até 40 turnos sinalizados (falso positivo ≤ 5 % libera o `rewrite`); média de fundamentação do juiz
≥ 4,5 e ≤ 10 % dos turnos amostrados com nota < 4; κ entre dataset e rótulos do usuário registrado.

## Out of scope

- Grafo de conhecimento, PyReason/Datalog, regras FOL (domínio sem DAG de dependências; RAM).
- Reescrita corretiva ligada por padrão; bloquear respostas.
- Atalho sem LLM para consultas compostas, rótulo "provável" e busca híbrida BM25+RRF: registrados como
  ideias futuras no roadmap ("Futuro — do artigo KDMiLe 2025"), dependem da medição desta change.
