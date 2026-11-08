## Why

O `evi-study-calendar` (#66) só deixa mexer na grade **reenviando um `.csv`**, e desde 30a2fca o import
só fala pelas disciplinas que o arquivo contém. Com duas grades (dois CSVs), o usuário hoje **não
consegue**: remover uma disciplina inteira, apagar um encontro, ver o que está publicado ou em rascunho,
republicar rascunhos cuja pergunta expirou ou foi invalidada (ficam órfãos) nem marcar um dia "sem aula"
sem editar e reenviar a planilha. Prioridade de produto (`openspec/config.yaml`): **ações de
produtividade (agenda)** — a agenda "Estudos" precisa refletir a semana real sem o usuário ir ao Google
Calendar consertar à mão. Tudo determinístico, só o dono, com a mesma pergunta `s1:` de uso único.

## What Changes

- **`/grade`** (sem argumento) passa a mostrar a visão por disciplina: encontros publicados, rascunhos
  (novos e alterações pendentes), removidos, dias sem aula, próxima data e próximas provas/entregas; a
  ajuda vai no rodapé. Sem grade: a ajuda atual.
- **`/grade <disciplina> [pag N]`**: lista os encontros (15 por página, abre na página da próxima data),
  com o estado de cada um (📅 publicado, ✏️ rascunho, 🚫 sem aula).
- **`/grade publicar [disciplina]`**: nova pergunta `study_publish` com os rascunhos (reaproveita
  `study.publish`, até 40 por toque). Sem `EVI_STUDY_CALENDAR_ID` válido: recusa na hora, sem pergunta.
- **`/grade apagar <disciplina>`** e **`/grade apagar <disciplina> <dd/mm>`**: pergunta de remoção
  (`study_remove`) com botões 🗑 Apagar da agenda / ↩ Manter, separando o que sai do Google do que é só
  local; lembretes de prova/entrega cancelados; material guardado fica.
- **`/grade sem aula <disciplina> <dd/mm>`**: pergunta que apaga a(s) aula(s) do dia e grava um marcador
  `sem_aula` manual, respeitado em reimportações (o `.csv` não recria a aula).
- **`/grade descartar rascunhos [disciplina]`**: só local (nunca chama o Google), com pergunta.
- `study.remove` ganha o teto de 40 por toque (hoje só o publicar tem). Resolução de disciplina por nome
  sem acento/caixa, exata ou por prefixo de palavras; ambígua → lista para escolher, nunca adivinha.

## Impact

Novo: `agent/services/study_manage.py`, cenários `tests/sim/scenarios/study/SIM-STUDYM-*`. Alterado:
`agent/services/study.py` (`remove`, `plan_import`), `agent/db.py` (coluna `study_sessions.origin`),
`agent/services/chat_commands.py` (roteamento de `/grade …`), `agent/services/help_text.py`, docs.
Spec: `tools-productivity`. Sem container novo, sem porta, sem tool do LLM, **0 chamadas de LLM**.
Ordem: fila #79, **antes do `evi-approval-inbox` (#68)**, que migra as confirmações `s1:` (nenhum tipo
de pendência novo é criado aqui; só payloads de `study_publish`/`study_remove`).

## Validação em uso real

Janela de 4 semanas a partir do primeiro uso: 0 correções manuais na agenda "Estudos" para tirar
disciplina/encontro (perguntar ao usuário no relatório semanal); ≥ 1 uso de `/grade apagar` ou
`/grade sem aula` com 🗑 confirmado e o evento de fato fora do Google (`study_sessions.status='removed'`
com `event_id` limpo); 0 eventos fora do fluxo de estudo apagados (auditoria: só `event_id` de
`study_sessions`); 0 rascunhos com mais de 7 dias sem pergunta ativa depois do primeiro `/grade publicar`.

## Out of scope

- Editar campos de um encontro (horário, sala, descrição) por comando: continua pelo `.csv`.
- Linguagem natural ("apaga a disciplina X") e tool do LLM para a grade.
- Desfazer uma remoção ou um "sem aula" por comando dedicado (reenviar o `.csv` recria o que foi
  apagado; apagar o marcador `sem_aula` com `/grade apagar <disciplina> <dd/mm>` e reenviar recria a aula).
- Apagar material guardado ou o índice RAG de uma disciplina removida.
- Caixa de aprovação unificada / `/pendentes` (`evi-approval-inbox`).
- Ler a agenda real (`list_events`) para achar eventos sem `event_id` próprio.
