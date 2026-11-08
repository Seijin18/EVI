## ADDED Requirements

### Requirement: The imported schedule can be inspected per discipline
`/grade` with no argument SHALL show, per discipline, the number of published, draft (new and pending changes), cancelled ("sem aula") and removed sessions, the next date and the next exams/deliveries, with the management commands in the footer; with no schedule it SHALL show the import help. `/grade <disciplina> [pag N]` SHALL list that discipline's sessions in date order, 15 per page, opening on the page with the next date, with the state of each one. These commands SHALL only read local data (no Google call), SHALL answer only the owner's own typed text and SHALL make no LLM call.

#### Scenario: SCN-STUDYM-01
- **GIVEN** Metodologia published (12 sessions) and Estatística imported from a second CSV but still in draft (8 sessions)
- **WHEN** the owner sends `/grade`
- **THEN** the reply shows "Metodologia" with 12 published and "Estatística" with 8 drafts and the hint `/grade publicar`, and no Google call is made

#### Scenario: SCN-STUDYM-02
- **GIVEN** Estatística has 32 sessions and the next one is the 18th in date order
- **WHEN** the owner sends `/grade estat`
- **THEN** page 2 of 3 is shown (sessions 16–30) with "/grade estat pag 3" as the next page

### Requirement: Draft sessions can be published or discarded without re-sending the CSV
`/grade publicar [disciplina]` SHALL create a new publish question with the draft sessions (of that discipline, or all), using the same single-use `s1:` confirmation and the 40-items-per-tap limit; when the study calendar is not configured or is the main calendar it SHALL refuse immediately without creating a question. `/grade descartar rascunhos [disciplina]` SHALL ask before discarding, SHALL discard only drafts that were never published (no own event id) and SHALL never call Google; drafts that hold an event id SHALL be kept and reported as pending changes. Each management command SHALL invalidate the chat's earlier open questions of the same kind.

#### Scenario: SCN-STUDYM-03
- **GIVEN** a CSV import whose publish question was invalidated by a later import, leaving 8 Estatística drafts
- **WHEN** the owner sends `/grade publicar estatistica` and taps ✅ Publicar
- **THEN** the 8 sessions are created in the Estudos calendar and the old question's button answers that it expired

#### Scenario: SCN-STUDYM-08
- **GIVEN** 5 new drafts and 1 draft that changes an already published event
- **WHEN** the owner sends `/grade descartar rascunhos` and taps 🗑 Descartar rascunhos
- **THEN** the 5 new drafts become removed with no Google call, and the reply says 1 pending change was kept

### Requirement: A discipline or a single session can be removed from the study calendar on request
`/grade apagar <disciplina>` and `/grade apagar <disciplina> <dd/mm>` SHALL ask a separate removal question with distinct buttons "🗑 Apagar da agenda" and "↩ Manter" (never ✅), stating how many events leave the Google study calendar, how many items are only local and how many reminders are cancelled, listing at most 10 sessions. On 🗑 the EVI SHALL delete only events whose id was recorded by the study flow, SHALL mark a session removed only after its delete succeeded, SHALL cancel its exam/delivery reminders, SHALL keep stored material, SHALL process at most 40 sessions per tap (also for removals coming from a CSV import) and SHALL leave other disciplines untouched. ↩ SHALL change nothing.

#### Scenario: SCN-STUDYM-04
- **GIVEN** Metodologia (12 published events) and Estatística (10 published events, 1 exam with 2 reminders) from two CSVs
- **WHEN** the owner sends `/grade apagar estatística`, first taps ↩ Manter, sends it again and taps 🗑 Apagar da agenda
- **THEN** the first tap changes nothing; after the second, the 10 Estatística events are deleted, its 2 reminders are cancelled, and the 12 Metodologia events are untouched

#### Scenario: SCN-STUDYM-06
- **GIVEN** a removal question covering 55 published sessions
- **WHEN** the owner taps 🗑 Apagar da agenda
- **THEN** 40 events are deleted and the reply says 15 remain and how to continue

### Requirement: A class day can be cancelled without editing the CSV
`/grade sem aula <disciplina> <dd/mm>` SHALL ask a removal question listing that day's classes of the discipline; on 🗑 it SHALL record a manual `sem_aula` marker and then delete those classes' own events. A later import of a CSV for that discipline SHALL honour the manual marker: it SHALL not recreate the cancelled class and SHALL not offer to remove the marker. A day with no class SHALL get a clear "no class on that day" reply and no question.

#### Scenario: SCN-STUDYM-05
- **GIVEN** Metodologia published with a class on 14/11 at 19:00
- **WHEN** the owner sends `/grade sem aula metodologia 14/11`, taps 🗑 Apagar da agenda and later re-sends the same Metodologia CSV
- **THEN** the 14/11 event is deleted, the day shows as "sem aula" in `/grade metodologia`, and the re-import creates nothing for 14/11 and asks nothing about it

### Requirement: Discipline names are resolved strictly and never guessed
Management commands SHALL resolve the discipline without accents or case: an exact name wins; otherwise every typed word SHALL prefix a distinct word of the name. With one match the command proceeds; with 2–5 matches the EVI SHALL list them with the full command for each and act on none; with more it SHALL ask for more letters; with none it SHALL say the discipline is not in the schedule and list the existing ones. Every name shown SHALL be sanitized to one plain-text line.

#### Scenario: SCN-STUDYM-07
- **GIVEN** disciplines "Estatística Aplicada" and "Estatística Descritiva"
- **WHEN** the owner sends `/grade apagar estat`
- **THEN** the EVI lists both with `/grade apagar Estatística Aplicada` and `/grade apagar Estatística Descritiva`, creates no question and deletes nothing
