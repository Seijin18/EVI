## ADDED Requirements

### Requirement: Stateful data is backed up daily, encrypted
A daily job outside the EVI process SHALL write, for `evidb`, `windmill` (`pg_dump -Fc`), the Postgres globals, `data/contact_memory`, `EVI_WORKSPACE` and `.env`, a backup encrypted with a GPG public key and a manifest with SHA-256 and row counts. No plaintext dump SHALL be written to disk. It SHALL keep the 7 latest daily and 4 weekly backups, SHALL refuse to run without a recipient or with less than 2 GB free, and a failed run SHALL NOT delete or promote anything.

#### Scenario: SCN-BKP-01
- **GIVEN** a configured recipient and a healthy Postgres
- **WHEN** `scripts/evi-backup` runs
- **THEN** a dated directory with encrypted files and a `MANIFEST.json` exists, every file has mode 0600, and no unencrypted dump is on disk

#### Scenario: SCN-BKP-02
- **GIVEN** 9 daily backups and the disk below 2 GB free
- **WHEN** the job runs
- **THEN** it exits non-zero without deleting any backup and records `last_error`

### Requirement: Backups are proven restorable
A weekly `--verify` SHALL check, without any private key on the machine, the SHA-256 of every file against the manifest and that each file is encrypted to the expected recipient, and report "integrity only". When the user supplies the private key at run time (`--verify-key <file>`), it SHALL decrypt, restore the latest backup into a disposable Postgres container without network and compare, for each agent table, the restored row count with the range the manifest recorded before and after the dump (rows can change while the backup runs); a verification that compared no table SHALL fail. No private key SHALL be installed by the EVI.

#### Scenario: SCN-BKP-03
- **GIVEN** the latest backup and a private key passed with `--verify-key`
- **WHEN** `evi-backup --verify --verify-key <file>` runs
- **THEN** both databases restore in a throwaway container and each agent table's row count is within the range recorded in the manifest
- **AND** without `--verify-key` the same command reports "integrity only" and restores nothing

#### Scenario: SCN-BKP-04
- **GIVEN** a backup file truncated by half
- **WHEN** `evi-backup --verify` runs
- **THEN** it fails on the SHA-256 check and records the error

### Requirement: Missing or failing backups reach the user
The watchdog SHALL send one Telegram alert when the last successful backup is older than 36 hours or the last verification failed, and one message when it recovers.

#### Scenario: SCN-BKP-05
- **GIVEN** a last successful backup 40 hours old
- **WHEN** the watchdog runs twice
- **THEN** exactly one alert is sent, and one recovery message follows the next successful backup
