## ADDED Requirements

### Requirement: Local tools can ask the EVI to notify the user
The system SHALL expose `POST /notify`, requiring `X-Api-Key` when `EVI_API_KEY` is set, accepting `text` (1–1000 characters after trimming) and an optional `source` slug (`[a-z0-9][a-z0-9-]{0,31}`, default `externo`). It SHALL deliver `🔔 <source>` followed by the text to the user's Telegram chat (`TELEGRAM_CHAT_ID`) without `parse_mode`, SHALL NOT call an LLM, and SHALL NOT write the text to session memory, `turn_log` or any prompt. It SHALL answer 200 with `delivered: true` and the Telegram `message_id` on success, 422 for invalid input, 503 when Telegram is not configured and 502 when Telegram rejects or does not answer.

#### Scenario: SCN-NOTIFY-01
- **WHEN** a client with a valid key posts `{"text": "Tarefa #2 esperando você", "source": "orquestrador"}`
- **THEN** the user's Telegram chat receives "🔔 orquestrador\nTarefa #2 esperando você" and the response is 200 with `delivered: true`

#### Scenario: SCN-NOTIFY-02
- **WHEN** the text is empty, longer than 1000 characters, or `source` is "Orq Uestrador!"
- **THEN** the response is 422 and nothing is sent

### Requirement: Notifications are rate-limited per source
The system SHALL accept at most `EVI_NOTIFY_RATE_PER_HOUR` (default 20) notification attempts per `source` in any 60-minute window and SHALL answer 429 without sending beyond that. Rejected (429) requests SHALL NOT count toward the window; attempts that reach Telegram SHALL count whether or not delivery succeeded.

#### Scenario: SCN-NOTIFY-03
- **GIVEN** `EVI_NOTIFY_RATE_PER_HOUR=2`
- **WHEN** the same source posts three notifications within a minute
- **THEN** the first two are sent and the third gets 429 and is not sent, while another source is still accepted

### Requirement: Notifications are logged without their content
Each `POST /notify` attempt SHALL append one JSON line to `notify.jsonl` in `EVI_LOG_DIR` with timestamp, `source`, text length, `delivered`, failure `reason` and HTTP status, and SHALL NOT record the text.

#### Scenario: SCN-NOTIFY-04
- **WHEN** a notification is sent and another is rejected for rate limit
- **THEN** `notify.jsonl` has two lines with `delivered` true and false (`reason: rate_limited`), and neither contains the text
