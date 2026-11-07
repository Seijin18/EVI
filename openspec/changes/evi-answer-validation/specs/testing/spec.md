## ADDED Requirements

### Requirement: Evaluations report confidence intervals and per-model results
Each LLM evaluation (`debt`, `task`, `promise`, `answer`) SHALL print the 95 % Wilson interval next to its accuracy, SHALL accept `--min-lower-bound` to gate on the interval's lower bound, and with `--per-model` SHALL run each configured model separately and require the threshold on every one.

#### Scenario: SCN-VAL-05
- **GIVEN** an evaluation with 28 cases and 28 correct answers
- **WHEN** it is printed
- **THEN** the interval's lower bound is about 0.88, and `--min-lower-bound 0.9` makes it fail

### Requirement: Dataset labels can be checked against an independent annotator
`llm-eval label-sheet <kind> --n N` SHALL write a shuffled CSV without the expected label, and `llm-eval kappa <kind> --sheet <file>` SHALL report Cohen's kappa and the raw agreement between the filled sheet and the dataset, listing the disagreeing case ids.

#### Scenario: SCN-VAL-06
- **GIVEN** a filled sheet that disagrees with the dataset on 4 of 40 cases
- **WHEN** `kappa` runs
- **THEN** it prints the agreement (90 %), kappa, and the 4 case ids

### Requirement: A sample of chat answers is graded by an independent judge
With `EVI_ANSWER_JUDGE_RATE` (default 0 = disabled, opt-in; for example 0.1 samples about 10 % of turns) a real, non-scheduled, non-forwarded chat turn SHALL be graded in the background, after the reply was sent, by the structured LLM task `ANSWER_JUDGE` using a model family different from the responder's, receiving only the user message, the reply and the tool results (third-party text wrapped as external data). It SHALL return integers 1–5 for groundedness, correctness, completeness and clarity and no free text; only the integers SHALL be stored on the turn. A failed or capped call SHALL store nothing and never affect the reply.

#### Scenario: SCN-VAL-07
- **GIVEN** a sampled turn whose reply cites a date that no tool returned
- **WHEN** the judge grades it
- **THEN** groundedness is at most 2, the integers are stored on the turn, and no text from the turn is stored

### Requirement: The weekly report shows answer quality signals
The weekly report SHALL include the rate of flagged turns by kind, the mean of each judge dimension with the share of sampled turns graded below 4, and the 👍/👎 reaction and button counts.

#### Scenario: SCN-VAL-08
- **GIVEN** 40 real turns of which 3 are flagged `unsourced_date` and 5 were graded
- **WHEN** the weekly report is built
- **THEN** it shows 3 of 40 flagged by kind, the judge means over the 5 graded turns, and the reaction counts
