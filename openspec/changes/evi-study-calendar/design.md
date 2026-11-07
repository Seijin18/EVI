## Context

- Telegram: só voz é baixada hoje (`telegram_handler` l. ~165 com `telegram_poller.get_file_path` +
  `download_file`); documento e foto não são tratados. A Bot API baixa até 20 MB.
- Calendar via Windmill: `schedule_event` (cria, aceita `calendar_id`), `list_events`,
  `list_calendars`. **Não há** atualizar/apagar evento.
- RAG: `rag_tool.ingest_university_pdf` (PyMuPDF, chunks de 512, Qdrant, embeddings de
  `llm.build_embeddings`, padrão Ollama `nomic-embed-text`).
- Lembretes: `services/reminders.py` + loop in-process. Briefing: `briefing.assemble_briefing`
  monta as seções. Mount do host: `./watched_folders:/watched_folders`.
- Confirmação por botão: padrão `callback_data` do briefing (`b1:`) e da política (`p1:`).

## Decisions

### 1. CSV
`study_csv.parse(text) -> (rows, errors)`. Delimitador detectado (`;` ou `,`), UTF-8 com/sem BOM.
Colunas obrigatórias `disciplina`, `data`; `inicio`/`fim` obrigatórios para `aula`/`prova`.
Colunas extras são ignoradas com aviso. `tipo` ∈ `aula, prova, entrega, seminario, sem_aula`
(padrão `aula`) e `curso` ∈ `graduacao, mestrado` (opcional). Erros: data inválida, `fim ≤ inicio`,
duplicata da chave, `sem_aula` sem aula correspondente (aviso). A chave estável é
`sha1(disciplina normalizada + data + inicio)`.

### 2. Importar e publicar
1. CSV recebido (documento `.csv`) → `parse` → relatório:
   "3 disciplinas, 41 aulas, 2 provas, 3 entregas, 1 sem aula · 2 erros (linhas 7, 19) · choques
   com a agenda: 1". Os choques são consultados uma vez com `list_events` no intervalo.
2. Botões ✅ publicar / ✖. Com erros, publica só as linhas válidas e diz quais ficaram de fora.
3. Diff contra `study_sessions`: cria, atualiza (campos mudaram) e **pergunta** antes de remover
   linhas que sumiram ("5 encontros não estão mais no CSV — remover da agenda?").
4. Eventos na agenda cujo nome contém "Estudos" (via `list_calendars`). Se não existir, pede ao
   usuário para criá-la (o EVI não cria agendas: menos escopo de OAuth). O id do evento é
   guardado em `study_sessions.gcal_event_id`, e a chave vai na descrição do evento.
5. `sem_aula` remove o evento daquela data. `prova`/`entrega` criam lembretes 7 d e 1 d antes
   (09:00) via `reminders`.

Tabela `study_sessions(key pk, discipline, course, date, start_time, end_time, kind, description,
location, gcal_event_id, updated_at)`.

### 3. Windmill
`update_event(calendar_id, event_id, fields)` e `delete_event(calendar_id, event_id)`, com o mesmo
padrão e envelope de `schedule_event`; operações no `integrations/windmill.py`; fakes da simulação.

### 4. Material
Documento ou foto no chat do usuário (não `.csv`) → baixa (≤ 20 MB; acima, avisa e sugere a pasta)
→ `sha256` (já existe → oferece só reassociar). Associação:
- legenda vazia: aula de hoje; senão a mais próxima em ±3 dias (anterior preferida); senão "qual
  disciplina?" com botões das disciplinas;
- legenda `disciplina [DD/MM] [tipo]`: casamento por prefixo/apelido (sem acento, minúsculas);
- tipo ∈ `aula` (padrão), `leitura`, `plano`, `enunciado`, `anotacao`.

A confirmação traz botões ✅ · outra aula · outra disciplina · não é de estudo. Com ✅, o arquivo
vai para `/watched_folders/estudos/<curso>/<disciplina>/<AAAA-MM-DD>/<nome>` e é gravado em
`study_material(hash pk, session_key, discipline, kind, path, original_name, received_at)`.
Extração de texto: PDF (PyMuPDF), DOCX (`python-docx`), PPTX (`python-pptx`); imagem e outros são
só guardados. O texto vai ao Qdrant (coleção da universidade) com metadados `discipline`,
`session_date`, `kind`. `plano` e `enunciado` só ficam marcados: transformar em prazo é
`evi-study-summaries`. Um álbum (vários arquivos) recebe uma confirmação só.

### 5. Briefing e comandos
- Manhã, dia com aula: "📚 19:00 Metodologia — Revisão bibliográfica · 2 materiais" (sem material:
  "sem material ainda"). Vem antes das dívidas e conta no teto de linhas.
- `/estudos`: por disciplina, as próximas aulas e quantas das passadas estão sem material.
- `/grade modelo`: envia o CSV de exemplo como documento.

### 6. Sem LLM
Parse, associação, briefing e comandos são determinísticos. O único custo externo é o embedding
(local por padrão) e as chamadas Windmill ao Google.

## Riscos

- **CSV mal formatado**: o relatório por linha + publicação parcial evitam importar lixo.
- **Associação errada**: sempre confirmada; "outra aula" corrige.
- **Agenda errada**: o EVI só mexe em eventos com a chave na descrição e na agenda "Estudos".

## Out of scope

Resumos e LLM; Moodle/Classroom; grupo da turma; criar agenda; arquivos > 20 MB pelo Telegram.

## RAM

Sem container novo. `python-docx`/`python-pptx` são puros Python (poucos MB).

## Sincronização com o código e decisões (2026-11-07)

Conferido contra o código atual (depois de arquivar contact-policy, contact-identity, conversation-search,
backup-restore e answer-validation); valem as decisões acima, com:

- **Agenda "Estudos" por ID (decisão)**: o escopo OAuth atual (`calendar.events`) **não lista agendas**, então a
  escolha "por nome" não funciona. A agenda é informada por `EVI_STUDY_CALENDAR_ID` (ID completo,
  `…@group.calendar.google.com`, criada pelo usuário no Google Calendar). Sem a variável: `/grade` gera o relatório
  e os choques, mas **publicar é recusado** com a explicação de como configurar. Os scripts recebem `calendar_id`
  no payload (o do estudo, não o `WINDMILL_CALENDAR_ID` do dia a dia).
- **Update/delete**: `calendar.events` já permite atualizar e apagar; o que falta é código (`update_event.py`,
  `delete_event.py`). **Implantar** os scripts no Windmill (`scripts/wmill-sync.sh`) é ação do usuário em produção;
  antes disso, publicar/remover falham com mensagem honesta ("script não implantado"). Os testes usam o fake.
- **Confirmações persistidas (decisão)**: tabela `study_pending(id, kind, payload JSONB, chat_id, created_at,
  expires_at, consumed_at)` (em vez da memória do `p1:`, que some num reinício e não suporta o prazo de 30 dias do
  material). Prefixo de callback próprio `s1:y|n:<id>`, uso único, ligado ao chat e ao usuário permitidos, TTL 24 h
  para publicar/remover e 30 dias para material; ramo próprio em `process_telegram_update`. O `evi-approval-inbox`
  migra isso depois (`study_publish`, `study_remove`, `study_material`).
- **Sem tool do LLM**: o fluxo é determinístico (sem `@tool`), então não entra em `WRITE_TOOLS`; o serviço chama o
  RAG em código (`ingest_university_pdf` não passa por `@guarded_write` quando chamado direto).
- **`/grade modelo` como documento**: não existe `sendDocument`; entra em `telegram_notify` (task 1.1).
- **Briefing**: as dívidas são um grupo dentro da seção WhatsApp; a seção "📚 Estudos" nova entra em `LIMITS`,
  `COLLAPSE_ORDER`, nos títulos e na lista de fontes de `assemble_briefing`, antes da seção WhatsApp.
- **Dependências**: `python-docx` e `python-pptx` entram pinadas em `requirements.txt` (rebuild do `agent-api`).
- **Embedding**: padrão Ollama (`nomic-embed-text`); se indisponível, o material é guardado e marcado
  `sem_indice` (reindexável depois), nunca descartado.
- **Backup**: `watched_folders/estudos` **entra** no backup cifrado (novo tar `estudos.tar.gpg`, só se o diretório
  existir), senão restaurar o banco deixaria `study_material.path` apontando para nada (task 2.3).
- **Testes**: o fake do Google ganha PATCH/DELETE de evento (task 1.3).

### Decisões da revisão da task 1.4 (2026-11-07)

- **Publicar nunca apaga**: o `sem_aula` cancela aulas só pela pergunta de remoção (`study_remove`), que as lista
  ("Sem aula: <disciplina> dd/mm hh:mm"); a aula só vira `removed` se o `delete_event` deu certo. A linha `sem_aula`
  é um registro (`published`, sem Google) e suprime as aulas correspondentes em reimportações.
- **Mudança de horário = atualização no lugar**: linha sumida + linha nova com a mesma disciplina, data e tipo
  (pareamento único) vira `update_event` sobre o `event_id` antigo, com nova chave; pareamento ambíguo mantém
  criar + perguntar remoção. Lembretes são cancelados e refeitos com a sessão.
- **Publicação**: síncrona, no máximo 40 itens por ✅ (o resto fica `draft`; reenviar o `.csv` continua), `answer_callback`
  antes do laço. Sem `list_events` não há como deduplicar um evento criado cuja resposta deu timeout: a mensagem manda
  verificar a agenda Estudos antes de reenviar.
- **Pendências obsoletas**: cada novo import do dono invalida `study_publish`/`study_remove` anteriores ainda não
  consumidas, e remover reconfirma que a sessão continua marcada.
- **Calendário**: `EVI_STUDY_CALENDAR_ID` igual a `primary` ou ao `WINDMILL_CALENDAR_ID` é recusado.
- **Choques**: só **dentro da grade** (sem consultar a agenda real com `list_events`; fica para um change futuro).
