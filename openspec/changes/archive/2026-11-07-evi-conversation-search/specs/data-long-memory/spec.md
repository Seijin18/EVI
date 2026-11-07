## ADDED Requirements

### Requirement: A term can be searched inside one contact's local conversation
The agent SHALL expose a read-only tool `search_whatsapp_conversation(contact, term, days, limit)` that searches the contact's local timeline (never the Evolution API, never an LLM) for the term, ignoring accents and case, and matching only the message text, not the speaker prefix. The contact SHALL be resolved by name or phone with people preferred over groups and the `@lid` alias mapped to the canonical JID. Each result SHALL show the local date and time, who spoke (the user or the contact) and the immediately preceding and following messages as context. Third-party text SHALL be delimited with `wrap_external`. The reply SHALL NOT exceed 3000 characters and SHALL state how many matches were left out. The tool SHALL NOT write to any store nor trigger a backfill.

#### Scenario: SCN-CSR-01
- **GIVEN** Lígia's timeline holds, three days ago, "[eu] quem leva o projetor?" followed by "[Ligia Matsuda] o Marcelo leva amanhã"
- **WHEN** the user asks on Telegram "tem algo sobre o Marcelo na conversa com a Lígia?"
- **THEN** the agent calls `search_whatsapp_conversation`, the reply quotes the contact's message with its date and time and shows "você: quem leva o projetor?" as context, and no Evolution request is made

#### Scenario: SCN-CSR-02
- **GIVEN** every incoming message in Lígia's timeline starts with the prefix "[Ligia Matsuda]" and one message body says "MARCÉLO chegou"
- **WHEN** the term "ligia" is searched and then the term "marcelo"
- **THEN** "ligia" matches no message through the prefix alone and "marcelo" matches "MARCÉLO chegou"

#### Scenario: SCN-CSR-03
- **GIVEN** Lígia's timeline has 120 messages in the last 30 days and none mentions "orçamento"
- **WHEN** the term "orçamento" is searched
- **THEN** the reply says nothing was found in the last 30 days among 120 messages and quotes no message

#### Scenario: SCN-CSR-04
- **GIVEN** two different people named "Felipe" exist in the contact registry
- **WHEN** a term is searched in the conversation with "Felipe"
- **THEN** no timeline is read and the reply lists both people and asks which one

#### Scenario: SCN-CSR-05
- **GIVEN** 40 messages in a contact's timeline match the term
- **WHEN** the term is searched with the default limit
- **THEN** the most recent matches that fit are shown (at most ten), the reply has at most 3000 characters in total, no delimiter is cut, and it ends with "mostrando N de 40" where N is the number actually shown

#### Scenario: SCN-CSR-06
- **GIVEN** a known contact with no local timeline file
- **WHEN** a term is searched in their conversation
- **THEN** the reply says there is no local history and offers to fetch it from WhatsApp if the user asks, and no backfill nor Evolution request happens

#### Scenario: SCN-CSR-07
- **GIVEN** the contact resolves only to a group JID
- **WHEN** a term is searched in that conversation
- **THEN** the reply says group conversations are not searched and no file is read

### Requirement: Conversation search honours the contact policy
The conversation search SHALL check the contact policy for the canonical JID before opening the timeline. A contact whose reading is turned off SHALL get an explanation of how to turn it back on and SHALL NOT get any quoted message, even when old timeline data still exists. When the policy cannot be evaluated, the search SHALL be refused.

#### Scenario: SCN-CSR-08
- **GIVEN** Lígia's reading is turned off but her timeline file still mentions "Marcelo"
- **WHEN** "Marcelo" is searched in the conversation with Lígia
- **THEN** the reply explains that reading is off and how to turn it back on, quotes nothing, and the timeline file is not opened
