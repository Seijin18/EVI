## ADDED Requirements

### Requirement: The local painel reads reply debts with the contact's profile name
The system SHALL expose `GET /painel/whatsapp/pending`, requiring both `X-Api-Key` and `X-Painel-Key` (`EVI_PAINEL_KEY`, at least 16 characters), built by code without any LLM call. It SHALL return the same `items`, `total` and `sem_nome` as `GET /whatsapp/pending`, each item adding `perfil` and `numero`. `perfil` SHALL be the contact's own profile label passed through `sanitize_contact_name`, only when `contato` is `null`, and `null` when the label is empty or replaced by the neutral label. `numero` SHALL be masked (`+55 DD •••• NNNN` for Brazilian numbers, `•••• NNNN` otherwise) or `null` when unknown. `GET /whatsapp/pending` SHALL keep omitting both fields.

#### Scenario: SCN-ISO-09
- **GIVEN** reply debts from a contact saved as "Ana", an unsaved contact whose pushName is "Bru 🌻\nsegunda linha" and number 5511988884127, an unsaved contact whose pushName is an instruction, and an `@lid` contact without a label
- **WHEN** the painel calls `GET /painel/whatsapp/pending` with both keys
- **THEN** Ana has `perfil` `null`, Bru has `perfil` "Bru 🌻" and `numero` "+55 11 •••• 4127", the instruction and the `@lid` have `perfil` `null`, and `GET /whatsapp/pending` still contains neither "Bru" nor `perfil` nor `numero`

#### Scenario: SCN-ISO-10
- **WHEN** the route is called without `X-Api-Key`, without `X-Painel-Key` or with a wrong one, or while `EVI_PAINEL_KEY` is empty or shorter than 16 characters
- **THEN** the response is 401, 401 and 404 respectively, and nothing is returned
