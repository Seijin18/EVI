## ADDED Requirements

### Requirement: Chat replies are checked against the turn's tool results
After a chat reply is produced, the service SHALL run a deterministic check (`EVI_ANSWER_VALIDATION`, default `shadow`; `off` disables it) that flags (a) `action_without_tool`: the reply claims a completed action in the first person past tense ("criei", "agendei", "enviei", "apaguei", "marquei", "movi", "adiei") while no write tool (`WRITE_TOOLS`) returned success in that turn, and (b) `unsourced_date` / `unsourced_number`: a date, a time or a number with at least 3 digits in the reply that appears in no tool result of the turn, in the user's message or in the "today/tomorrow" anchor. The tool results SHALL be reduced to a fingerprint (dates, times, numbers, ids) kept only in memory; no tool output SHALL be stored. In `shadow` mode the flagged kinds (never the reply text) SHALL be stored on the turn and counted in the weekly report, and the reply SHALL be sent unchanged. In `rewrite` mode (default off) an `action_without_tool` reply SHALL be replaced by a short deterministic message saying that the action could not be confirmed; `unsourced_*` flags SHALL never rewrite. A failure of the check SHALL never change or delay the reply.

#### Scenario: SCN-VAL-01
- **GIVEN** a turn in which `create_calendar_event` returned success and the reply says "agendei a reunião para amanhã às 15h" with 15:00 and tomorrow's date in the tool result
- **WHEN** the reply is checked
- **THEN** no flag is raised

#### Scenario: SCN-VAL-02
- **GIVEN** a turn with no write tool call and the reply "Pronto, agendei o dentista para sexta"
- **WHEN** the reply is checked
- **THEN** the turn is flagged `action_without_tool` and the reply is sent unchanged (shadow)

#### Scenario: SCN-VAL-03
- **GIVEN** a reply citing "23/11" while no tool result, user message or anchor contains that date
- **WHEN** the reply is checked
- **THEN** the turn is flagged `unsourced_date`, and the stored record holds only the kind

#### Scenario: SCN-VAL-04
- **GIVEN** `EVI_ANSWER_VALIDATION=rewrite` and the reply of SCN-VAL-02
- **WHEN** the reply is sent
- **THEN** the user receives the corrective message instead, and a reply flagged only `unsourced_date` is sent unchanged
