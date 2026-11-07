## Context

- Dados com estado: Postgres `postgres:15-alpine` (`./data/postgres`), bancos `evidb` (agent +
  Evolution; `POSTGRES_DB`) e `windmill` (+ roles de RLS criadas por `scripts/postgres-init/`);
  `./data/contact_memory`; `./EVI_WORKSPACE` (memória, `USER.md`, relatórios); `.env` (segredos).
- O watchdog (`scripts/evi-watchdog`) já roda fora do EVI a cada minuto, lê só chaves permitidas
  do `.env` e alerta no Telegram com estado em `XDG_STATE_HOME`. Reaproveitar o padrão.
- Disco: 85 GB livres; banco ~125 MB + ~23 MB; cada backup cifrado deve ficar < 200 MB.
- `age` não está instalado; `gpg` está.

## Decisions

### 1. Cifra com chave pública
`gpg --encrypt --recipient $EVI_BACKUP_GPG_RECIPIENT`. Só a chave **pública** fica na máquina; a
privada o usuário guarda fora dela (gerenciador de senhas / pendrive). Quem roubar o disco não lê
os dumps (contêm WhatsApp, e-mails, `.env`). O script recusa rodar sem destinatário e nunca grava
dump em claro em disco: `pg_dump | gpg > arquivo.gpg`.

### 2. O que entra
`docker compose exec -T postgres pg_dump -Fc -U $POSTGRES_USER <db>` para `evidb` e `windmill`;
`pg_dumpall --globals-only` (roles, necessárias para restaurar o Windmill); `tar` de
`data/contact_memory` e `EVI_WORKSPACE`; `.env` copiado. Tudo num diretório
`data/backups/daily/AAAAMMDD-HHMM/` (0700, arquivos 0600) com `MANIFEST.json`
(nome, bytes, sha256, linhas por tabela principal de `evidb`, versão do Postgres).

### 3. Retenção e espaço
Mantém os 7 diários mais recentes e 1 por semana (domingo) das últimas 4. Recusa começar com
< 2 GB livres (alerta). Falha em qualquer parte → não promove o diretório (`.partial` →
renomeado no fim), nada é apagado nessa execução.

### 4. Segundo destino
`EVI_BACKUP_EXTRA_DIR` (opcional): `rsync -a` do diretório do dia para lá; ausente/desmontado →
aviso, não falha o backup local. Sem credencial de nuvem.

### 5. Verificação de restauração
`--verify` decifra (precisa da chave privada **ou** `--verify-key`; sem ela, só confere SHA-256 e
formato e avisa "restauração não provada") num container `postgres:15-alpine` com
`--network none`, `--tmpfs`, limite de 256 MB, `pg_restore` de `evidb` e `windmill` e compara
contagem de linhas com o manifesto (±0). Como a chave privada não deve ficar na máquina, a
verificação semanal usa, por padrão, uma **chave de verificação** separada
(`EVI_BACKUP_VERIFY_KEY`), também listada como destinatária; o usuário decide se a instala.
Sem ela, o modo é "integridade" (sha256 + `pg_restore --list`), que já pega arquivo truncado.

### 6. Alerta
Cada script grava `~/.local/state/evi/backup.json` (`last_ok_at`, `last_verify_ok_at`,
`last_error`). O watchdog lê o arquivo: backup > 36 h ou verify falho → **um** alerta, e **um**
"✅ backup normalizado" depois. `make status` imprime a idade.

### 7. Segurança
Sem rota nova, sem porta, sem segredo novo no EVI; o script lê do `.env` só as chaves que usa
(padrão do watchdog) e nunca imprime valores. Os arquivos ficam fora do git (`.gitignore`).

## Out of scope
Sem container novo permanente (o do verify vive segundos, 256 MB, `--rm`); sem portas.

## Sincronização com o ambiente (2026-11-07)

Conferido contra o ambiente real; o texto acima vale com estas correções e decisões:

- **Números**: `evidb` 144 MB (inclui as tabelas do Evolution — não existe banco `evolution`; `Message` ≈ 120 MB),
  `windmill` 24 MB, `contact_memory` 1,8 MB, `EVI_WORKSPACE` 252 KB, `.env` ≈ 6 KB; 68 GB livres. O manifesto lista
  as tabelas do agente (messages, pending_commitments, turn_log, wa_conversation_state, whatsapp_contacts,
  wa_jid_alias, contact_policy, …) e, do Evolution, `"Message"`, `"Contact"`, `"Instance"`, `"Session"` (nomes
  qualificados: `messages` e `"Message"` coexistem), com contagens.
- **`pg_dump`**: `docker compose exec -T postgres sh -c 'pg_dump -Fc -U "$POSTGRES_USER" <db>'` (a variável é
  expandida dentro do container). `windmill` precisa de `pg_dumpall --globals-only` (papéis).
- **Verificação sem chave privada na máquina (decisão)**: o `--verify` semanal confere **integridade**: SHA-256 do
  manifesto, `gpg --list-packets` (cifrado para o destinatário esperado) e tamanhos plausíveis. A **restauração
  completa** (descriptografar, restaurar em container descartável e comparar contagens) roda só quando o usuário
  passa a chave privada na hora (`--verify-key <arquivo>`, mantida fora da máquina), e nos testes com chave
  efêmera. Não existe `EVI_BACKUP_VERIFY_KEY` instalada: isso reabriria o risco que a cifra fecha.
- **Container de restauração**: `--network none`, tmpfs, limite de memória **512 MB** com `shared_buffers`
  reduzido (256 MB não cobre `evidb` restaurado); medir na execução real.
- **Conteúdo**: entram `evidb`, `windmill`, globals, `data/contact_memory`, `EVI_WORKSPACE` e `.env`; ficam de fora
  `watched_folders/`, `logs/`, `data/payload_shapes`, Qdrant/Neo4j e `data/backups/`. `whatsapp_contacts_pre_identity_*`
  entra como qualquer outra tabela (é o rollback da migração e tem a mesma sensibilidade de `whatsapp_contacts`).
- **Segundo destino**: a retenção 7+4 vale também lá; destino desmontado/ausente → aviso e `extra_ok=false` no
  estado, sem falhar o backup local.
- **Estado**: `~/.local/state/evi/backup.json` (diretório novo; o watchdog só lê). `.gitignore` não muda (`data/` já
  cobre `data/backups/`).
- **Alerta**: com o host desligado ou `make down` o watchdog não roda — lacuna aceita e documentada no runbook.
- **Cópias antigas em texto puro** em `data/backups/` (cópias do `.env`, JSON de contatos) não são tocadas nem
  entram no backup: pendência do usuário (cifrar ou apagar).
- **Verify**: o script é de host e não há feature em `evi-test`; os Verify usam pytest e o próprio script (desvio
  registrado da convenção de `evi-test <feature>`).
- **Execução real (3.3)**: sem chave GPG do usuário no host, a execução real usa uma chave **efêmera** (GNUPGHOME
  temporário, diretório temporário apagado ao final) apenas para provar o pipeline sobre o banco real e medir tempo
  e tamanho; o backup de verdade, com o destinatário real, é pendência do usuário.
- **Limites da verificação (revisão da 2.1)**: sem chave privada, a integridade depende do `MANIFEST.json` em claro
  e do destinatário **configurado**; trocar arquivos e manifesto por outros cifrados à mesma chave não é detectável
  sem assinatura (declarado). A restauração completa usa chave informada na hora, importada em GNUPGHOME temporário
  (tmpfs de usuário quando existir), apagado também em SIGTERM/SIGHUP; a chave não pode ter senha para essa execução
  (exporte uma cópia sem senha). As contagens restauradas devem cair no intervalo [mín(antes,depois), máx(antes,depois)].
