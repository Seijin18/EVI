# Tools — productivity

## Purpose

Inbox organization, manual notes, and Windmill-backed task and email tools.
## Requirements
### Requirement: Inbox organizer
The tool `organize_inbox` SHALL classify files in `/watched_folders/inbox` and only move when `confirm=true`.

#### Scenario: SCN-FO-01
- **GIVEN** `lecture_notes.pdf`
- **WHEN** classify runs
- **THEN** destination is `/watched_folders/university`

#### Scenario: SCN-FO-02
- **GIVEN** dry-run (`confirm=false`)
- **WHEN** organizer runs
- **THEN** files are not moved

### Requirement: Manual notes
The tool `save_note_manual` SHALL write frontmatter Markdown under `inbox_ia/`.

#### Scenario: SCN-NOTE-02
- **WHEN** `./scripts/evi-test notes` runs
- **THEN** a note file is created or validated under inbox_ia

### Requirement: Tasks
The tool `create_task` SHALL POST to `WINDMILL_WEBHOOK_TASKS` with title and optional due_date.

#### Scenario: SCN-TASK-04
- **WHEN** task tool runs with mock or live Windmill webhook
- **THEN** success message is returned

### Requirement: Email summary
The tool `summarize_inbox` SHALL request summary via `WINDMILL_WEBHOOK_EMAIL`.

#### Scenario: SCN-EMAIL-03
- **WHEN** email tool runs with mock or live Windmill webhook
- **THEN** summary or success message is returned

### Requirement: Email live harness
The productivity test harness SHALL invoke `summarize_inbox` when `--live-windmill` is passed to the email feature.

#### Scenario: SCN-EMAIL-05
- **WHEN** `./scripts/evi-test email --live-windmill` runs
- **THEN** `summarize_inbox` is invoked and summary content is validated in the result

### Requirement: Delete emails by Gmail query
The tool `delete_emails_by_query` SHALL trash messages matching a Gmail search query via Windmill.

#### Scenario: SCN-UX-INBOX-02
- **WHEN** user asks to delete emails by sender/domain
- **THEN** agent can call `delete_emails_by_query` without requesting message IDs

### Requirement: A failed booking never marks a commitment scheduled
`confirm_commitments` SHALL gate `update_commitment_status(..., "scheduled", ...)` on the structured outcome of `schedule_event_result` / `create_task_result`. Deciding from the returned prose is not permitted: the previous `_tool_succeeded` matched the substring `"criad"`, so a Windmill error whose *detail* contained "criada" — or any English "created" — flipped the row to `scheduled` with nothing booked.

#### Scenario: SCN-CHAT-05
- **GIVEN** a pending commitment
- **WHEN** the booking returns `{"status": "error", "detail": "A tarefa nao pode ser criada: quota exceeded"}`
- **THEN** the row stays `pending`, `update_commitment_status` is not called, and the reply marks the line as failed
- **AND** the same holds for a transport sentinel (`Missing WINDMILL_*`) and for an unparseable body
- **AND** a genuine `{"status": "created"}` still schedules

### Requirement: Complete Google Tasks
The tool `complete_tasks` SHALL mark open Google Tasks as completed through the Windmill `complete_task` script (`WINDMILL_WEBHOOK_COMPLETE_TASK`), only on an explicit request in the user's own turn (write tool). Targets SHALL be resolved in code from the open tasks by case-insensitive title substring or short ID (`match`), or all open tasks (`all_open`), minus those matching `except_match`. With neither `match` nor `all_open` nothing SHALL be completed. The result SHALL list the tasks completed, kept and not matched, and any failure per task. `list_tasks` SHALL show a short ID per task. When a requested capability is missing the agent SHALL say so instead of inventing a restriction.

#### Scenario: SCN-TASK-06
- **GIVEN** open tasks "Avaliar PowerPoint do mestrado", "Implementar A" and "Implementar B"
- **WHEN** the user asks to finish all open tasks except the mestrado one
- **THEN** "Implementar A" and "Implementar B" are completed in Google Tasks and the mestrado task stays open

#### Scenario: SCN-TASK-07
- **WHEN** `complete_tasks` is called without `match` and without `all_open`
- **THEN** no task is completed and the tool asks which tasks to finish

#### Scenario: SCN-TASK-08
- **WHEN** a job, scheduled or external-content turn calls `complete_tasks`
- **THEN** the write guard blocks it and no task changes

### Requirement: The class schedule is imported from a standard CSV
The EVI SHALL accept a `.csv` sent in the user's Telegram chat with columns `disciplina;data;inicio;fim;descricao;tipo;local;curso` (`;` or `,`, dates `DD/MM/AAAA` or ISO, one row per class), SHALL report row-level errors and a summary before publishing, and SHALL publish only after ✅. Re-importing SHALL update changed rows, create new ones and ask before removing rows that disappeared, keyed by discipline + date + start time. `/grade modelo` SHALL return the example CSV. No LLM call SHALL be made.

#### Scenario: SCN-STUDY-01
- **WHEN** the user sends a CSV with 41 valid rows and one row whose end time is before its start
- **THEN** the EVI replies with the summary and "linha 7: fim antes do início", and creates nothing until ✅

#### Scenario: SCN-STUDY-02
- **GIVEN** a published schedule
- **WHEN** the user sends the same CSV with one class moved to 20:00 and one row removed
- **THEN** the moved class is updated in place, and the EVI asks before removing the other

### Requirement: Classes are published to the user's "Estudos" calendar
Published classes SHALL be created in the Google calendar whose name contains "Estudos" and SHALL be tracked locally in `study_sessions` with the calendar event id. The EVI SHALL only update or delete events it created there. `sem_aula` SHALL remove that date's class; `prova` and `entrega` SHALL create reminders 7 days and 1 day before at 09:00.

#### Scenario: SCN-STUDY-03
- **WHEN** the CSV has "Estatística;27/11/2026;08:00;10:00;P1;prova"
- **THEN** an event is created in "Estudos" and reminders are set for 20/11 and 26/11 at 09:00

### Requirement: Study material sent on Telegram is filed under the right class
A document or photo sent in the user's Telegram chat (other than a `.csv`) SHALL be associated with a class without an LLM: with no caption, today's class or the nearest one within ±3 days; with a caption, the named discipline (prefix or alias), optional `DD/MM` and optional type (`aula`, `leitura`, `plano`, `enunciado`, `anotacao`). The EVI SHALL ask for confirmation (✅, another class, another discipline, not study material) before storing it under `estudos/<curso>/<disciplina>/<data>/`, SHALL not duplicate a file with the same hash, and SHALL refuse files over 20 MB with guidance.

#### Scenario: SCN-STUDY-04
- **GIVEN** Metodologia has class today at 19:00
- **WHEN** the user sends `slides.pdf` with no caption
- **THEN** the EVI proposes "Metodologia, hoje" and stores the file only after ✅

#### Scenario: SCN-STUDY-05
- **WHEN** the user sends a PDF with caption "estat 27/11 leitura"
- **THEN** it is proposed for Estatística on 27/11 as `leitura`

### Requirement: Stored material is searchable by discipline and date
Text extracted from stored PDF, DOCX and PPTX material SHALL be indexed in the study knowledge base with discipline, class date and type, so that study questions can be answered from it.

#### Scenario: SCN-STUDY-06
- **GIVEN** a stored PDF for Estatística mentioning "regressão linear"
- **WHEN** the user asks what the material says about regressão linear
- **THEN** the answer is grounded on that PDF's chunks

### Requirement: Class days appear in the morning briefing
On a day with classes, the morning briefing SHALL show one line per class with time, discipline, description and the number of materials received (or "sem material ainda"). `/estudos` SHALL list, per discipline, the next classes and how many past classes have no material.

#### Scenario: SCN-STUDY-07
- **GIVEN** Metodologia today at 19:00 with 2 materials
- **WHEN** the morning briefing is assembled
- **THEN** it contains "📚 19:00 Metodologia — Revisão bibliográfica · 2 materiais"

### Requirement: Study material is part of the encrypted backup
The backup SHALL include the study material folder (`watched_folders/estudos`) when it exists, so that restoring the database does not leave `study_material` rows pointing at missing files.

#### Scenario: SCN-STUDY-08
- **GIVEN** the study folder exists and holds files
- **WHEN** the backup runs
- **THEN** an encrypted `estudos.tar.gpg` is written, listed in the manifest with its entry count, and checked by `--verify`

