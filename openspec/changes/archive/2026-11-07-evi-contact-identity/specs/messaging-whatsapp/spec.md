## ADDED Requirements

### Requirement: Contacts have a validated, unique phone identity
The contact registry SHALL classify every JID as `person`, `group`, `lid` or `other` and SHALL store, for each `person`, a validated `phone_e164` normalized with the Brazilian ninth-digit rule. Two `person` rows SHALL NOT share a `phone_e164`; an attempt to create one SHALL record the new row as a duplicate candidate of the existing contact (no `phone_e164` on the new row) and SHALL NOT create a second contact with the same number. A group row SHALL NOT hold a phone number nor a person's display name. Merging two contacts SHALL require explicit user confirmation and SHALL keep the discarded JID as an alias.

#### Scenario: SCN-CID-01
- **GIVEN** the inputs "(12) 99230-0986", "+55 12 992300986" and "5512992300986"
- **WHEN** they are normalized
- **THEN** all three yield `5512992300986` and are valid

#### Scenario: SCN-CID-02
- **GIVEN** "551298230098" (old eight-digit mobile format) and "123"
- **WHEN** they are normalized
- **THEN** the first yields `5512998230098` and the second is invalid

#### Scenario: SCN-CID-03
- **GIVEN** a contact exists for `5512992300986@s.whatsapp.net`
- **WHEN** the address book delivers `551292300986@s.whatsapp.net` (same person, no ninth digit)
- **THEN** no second contact is created and a duplicate candidate is recorded

#### Scenario: SCN-CID-04
- **GIVEN** a group JID stored with a phone and with a person's display name
- **WHEN** the identity migration runs twice
- **THEN** the group has no phone and no display name, its WhatsApp label is kept, and the second run changes nothing

### Requirement: Name lookup prefers people over groups and ignores accents
A contact lookup by name SHALL compare names without accents or case, SHALL return direct chats before groups, and SHALL ask the user to disambiguate only between distinct people. When exactly one candidate has the exact name, it SHALL be chosen.

#### Scenario: SCN-CID-05
- **GIVEN** one person and three groups, all labelled "Ligia Matsuda"
- **WHEN** the user asks about "Lígia"
- **THEN** the person's chat is used and no disambiguation question is asked

#### Scenario: SCN-CID-06
- **GIVEN** two different people both named "Felipe"
- **WHEN** the user asks about "Felipe"
- **THEN** the agent lists both with their numbers and asks which one

#### Scenario: SCN-CID-07
- **GIVEN** two contacts with the same `phone_e164`
- **WHEN** the user sends `/contatos duplicados`, picks the pair and taps ✅ on the confirmation
- **THEN** they are merged into one, the discarded JID is kept as an alias, the stricter contact policy prevails, and nothing is merged without the ✅

### Requirement: A merged contact keeps resolving to the kept one
After two contacts are merged, the discarded JID SHALL resolve to the kept JID (following at most three hops, never looping), later messages or syncs from the discarded JID SHALL NOT recreate a duplicate contact, and the stricter contact policy of the two SHALL prevail, including for an `@lid` learned afterwards. The merge SHALL abort without touching the database when the contact memory cannot be folded, and "apagar o que já guardei" SHALL also remove the set-aside copy of the discarded contact's memory.

#### Scenario: SCN-CID-08
- **GIVEN** a merge of two JIDs of the same person, the kept one blocked for reading
- **WHEN** the person later writes under an `@lid` that WhatsApp pairs with the discarded JID
- **THEN** the message is still dropped by the policy and no directory or contact row is recreated for the discarded JID
