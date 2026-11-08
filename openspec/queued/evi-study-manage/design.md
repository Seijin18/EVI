## Context

Conferido no código em 2026-11-07 (HEAD 30a2fca):

- `agent/services/study.py`: `import_csv` grava rascunhos e cria até duas perguntas (`study_publish` e
  `study_remove`), invalidando as anteriores do chat (`db.invalidate_study_pending`). `publish(payload)`
  só age sobre sessões ainda `draft` das `keys` do payload, até `MAX_PER_TAP = 40`. `remove(payload)`
  apaga só eventos com `event_id` próprio (`_cancel_class`: `delete_event` e, só se deu certo, `removed`
  + `cancel_study_reminders`); as chaves de `cancel` (aulas sob `sem_aula`) são reconferidas antes
  (`_covered`). **`remove` não tem teto por toque.** `handle_callback_reply` trata `s1:y|n|p<i>:<id>`.
- `plan_import` (30a2fca) só considera as sessões das disciplinas do arquivo; o índice de `sem_aula`
  (`_sem_index`) vem **só das linhas do arquivo** — um marcador gravado por outro caminho não seria
  respeitado e iria para a pergunta de remoção.
- `study_sessions(status ∈ draft|published|removed, event_id, calendar_id, row_hash, …)`. Um rascunho
  pode ter `event_id` (alteração pendente de um evento já publicado, ou o novo lado de uma aula movida
  depois de `transfer_study_event`).
- `agent/services/chat_commands.py`: `try_policy_command` só roda para texto digitado pelo dono (chat e
  remetente permitidos, não encaminhado) e devolve `PolicyReply(text, keyboard)`, enviado como texto
  puro. Hoje `/grade` = ajuda, `/grade modelo` = exemplo, `/estudos` = próximas aulas.
- Helpers reaproveitáveis: `study_csv.fold`/`normalize_discipline`/`session_key`, `study.sanitize_name`,
  `study._session_line`, `study._keyboard`, `study.new_pending`/`store_pending`, `study._calendar_problem`.

## Decisions

### 1. Módulo novo `study_manage.py`, sem tool do LLM
`study.py` já tem ~1270 linhas; os comandos de gestão ficam em `agent/services/study_manage.py`
(`handle_grade_command(text, chat_id, db_mod=None) -> PolicyReply | None`) e reaproveitam os helpers de
`study.py`. `chat_commands.try_policy_command` roteia `/grade …` (exceto `modelo`) para ele.
**Sem tool do LLM**: apagar da agenda é escrita destrutiva; uma tool entraria em `WRITE_TOOLS` e poderia
ser acionada por texto de material indexado no RAG (F54) ou por um turno agendado. Os comandos são poucos,
fixos e baratos de digitar; a `/ajuda` e o rodapé de `/grade` os mostram. Pedido em linguagem natural
fica de fora (vira lacuna do `evi-capability-gaps`, se aparecer).

### 2. Gramática (determinística, sem acento/caixa)
```
/grade                                   visão geral (ou ajuda, se não há grade)
/grade modelo                            inalterado
/grade publicar [disciplina]
/grade apagar <disciplina> [dd/mm]
/grade sem aula <disciplina> <dd/mm>
/grade descartar rascunhos [disciplina]
/grade <disciplina> [pag N]
```
As palavras `modelo`, `publicar`, `apagar`, `sem aula`, `descartar` são reservadas (uma disciplina com
esse nome é alcançada pelo nome completo depois de `apagar`/`publicar`). Data `dd/mm` ou `dd/mm/aaaa`
(ano ausente: o do encontro mais próximo de hoje com essa data na grade). Página por `pag N`, nunca um
número solto (disciplinas como "Cálculo 2"). Texto do comando limitado a 200 caracteres.

### 3. Resolução da disciplina
Candidatas = disciplinas de sessões não `removed` (para `apagar`/`descartar`, também as só em rascunho).
1. nome dobrado (`fold(normalize_discipline)`) igual → essa;
2. senão, toda palavra digitada (≥ 2 letras) é prefixo de uma palavra distinta do nome → candidatas;
3. 1 candidata → ela; 2–5 → "Qual delas?" com o comando completo de cada uma para copiar; > 5 → pedir
   mais letras; 0 → "Não achei a disciplina «x» na grade. Disciplinas: …" (até 10, sanitizadas).
Nunca escolhe sozinha entre duas. Diferente de `match_disciplines` (legenda de material), que aceita
qualquer palavra: aqui o erro custa um evento apagado, então é mais estrito.

### 4. Visão geral e listagem (só leitura)
`/grade`: por disciplina (ordem alfabética), "📅 N publicados · ✏️ N rascunhos (x novos, y alterações) ·
🚫 N sem aula · 🗑 N removidos · próxima: dd/mm hh:mm · prova dd/mm", até 3500 caracteres, rodapé com os
comandos. Se há rascunhos sem pergunta ativa: "use /grade publicar". `/grade <disciplina>`: 15 por página
em ordem de data, abre na página que contém a próxima data, "pág 2/4 · /grade <disc> pag 3". Removidos
não aparecem na lista (só na contagem). Nada aqui chama o Google.

### 5. Perguntas: só tipos existentes, mesmo `s1:`
Nenhum tipo novo de pendência (o `evi-approval-inbox` migra `study_publish`/`study_remove`/`study_material`):
- `publicar` → `study_publish {keys}` com os rascunhos da(s) disciplina(s) (sem `moved_from`: o rascunho
  movido já carrega o `event_id` e é atualizado no lugar; o lado antigo fica `removed` sem evento,
  invisível). Se `_calendar_problem(require=True)` → recusa na hora, sem criar pergunta.
- `apagar`, `sem aula`, `descartar` → `study_remove {keys, cancel, mark_sem_aula?}`. Texto da pergunta:
  "⚠️ Apagar <disciplina>: N encontro(s) — do Google (agenda Estudos): X · só local (rascunho/sem evento):
  Y · lembretes cancelados: Z · materiais guardados ficam", com até 10 linhas `_session_line` e "… e mais
  N". Botões **🗑 Apagar da agenda / ↩ Manter** (descartar: **🗑 Descartar rascunhos / ↩ Manter**). Nunca ✅.
- Cada comando invalida as perguntas **do mesmo tipo** ainda abertas daquele chat (a mais nova é a única
  que age; `remove`/`publish` reconferem o estado de cada chave de qualquer forma).
- O payload leva só chaves (≤ 400), nunca nomes digitados.

### 6. `remove` com teto e marcador `sem_aula`
- Até `MAX_PER_TAP = 40` chaves por toque, também no fluxo do `.csv`; o resto fica como está e a
  mensagem diz "restam N: repita o comando (ou reenvie o .csv)".
- `mark_sem_aula: [{discipline, date}]`: no 🗑, **antes** do laço, grava (upsert) a sessão `sem_aula`
  (`study_csv.session_key(..., kind="sem_aula")`, `status='published'`, `origin='manual'`, sem Google) e só então
  cancela as aulas de `cancel` (a reconferência `_covered` passa a enxergar o marcador gravado). ↩ não
  grava nada.

### 7. Marcador manual respeitado no import
Coluna nova `study_sessions.origin TEXT NOT NULL DEFAULT 'csv'` (`ALTER TABLE … ADD COLUMN IF NOT EXISTS`;
`csv` | `manual`). Em `plan_import`, marcadores `sem_aula` com `origin='manual'`, não `removed`, das
disciplinas do arquivo entram no índice de `sem_aula` junto com as linhas do arquivo e **nunca** vão para
`plan.remove`. Assim, reenviar o `.csv` não recria a aula cancelada nem pergunta para apagar o marcador.
Desfazer = `/grade apagar <disciplina> <dd/mm>` (o marcador aparece como "só local") e reenviar o `.csv`.

### 8. `descartar rascunhos`
Só rascunhos **sem** `event_id` (nunca publicados). Rascunhos com `event_id` são alterações de um evento
já no Google: descartar deixaria o banco diferente da agenda, então ficam e a resposta diz "N alterações
pendentes ficam: /grade publicar ou reenvie o .csv". Vira `study_remove` só com essas chaves; `remove`
não chama o Google para sessão sem `event_id` (já é assim em `_cancel_class`).

### 9. Sem LLM
Parsing do comando, resolução, listas, perguntas e remoção são determinísticos. **0 chamadas de LLM**
por turno ou por dia. Custo externo: as chamadas Windmill `delete_event`/`update_event`/`schedule_event`
que o usuário confirmar (≤ 40 por toque), como no #66.

## RAM e portas

Sem container novo, sem dependência nova, sem porta nova. Windmill segue em `127.0.0.1:8001` com os
scripts `update_event`/`delete_event` do #66 (implantar continua pendência do usuário); Evolution não é
tocada. Uma coluna nova em `study_sessions`.

## Riscos

- **Disciplina errada apagada**: resolução estrita, ambiguidade sempre pergunta, a pergunta lista o que
  sai do Google, botão 🗑 distinto, uso único com TTL 24 h, ≤ 40 por toque.
- **Apagar evento que não é do fluxo**: só `event_id` gravado em `study_sessions` (criado pelo fluxo) e só
  na agenda de estudos; nada é buscado por nome na agenda.
- **Reimport ressuscita o que foi apagado**: esperado para `apagar` (o `.csv` é a fonte da disciplina) e
  dito na resposta ("reenviar o .csv recria"); para `sem aula`, o marcador manual impede.
- **Pergunta obsoleta**: invalidação por tipo + reconferência de estado por chave.
- **Nome de disciplina com controle/bidi**: toda saída passa por `sanitize_name`; mensagens em texto puro.

## Out of scope

Editar campos por comando; linguagem natural/tool do LLM; desfazer por comando dedicado; apagar
material ou índice RAG; `/pendentes` e a caixa unificada (`evi-approval-inbox`); `list_events` para
achar eventos órfãos na agenda real; criar/renomear a agenda "Estudos".
