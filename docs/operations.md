# Operações

## Subir o EVI (`scripts/evi-start`)

```bash
./scripts/evi-start              # confere o host, sobe a stack, espera a saúde, liga o watchdog, mostra o resumo
./scripts/evi-start --check      # só verifica (não sobe nem altera nada)
./scripts/evi-start --graph      # inclui o Neo4j (profile `graph`)
make up                          # o mesmo, seguido de `make status`
```

O que ele confere, em ordem: Docker ativo; `.env` presente (modo 600) com as variáveis obrigatórias
(só presença, nunca imprime valores; Telegram e Gemini só se estiverem em uso); Ollama, se algum
provedor for `ollama`; espaço em disco e portas 8001/8002/8082 livres. Depois `docker compose up -d`,
espera cada serviço ficar `running`/`healthy`, liga o `evi-watchdog.timer` e lê `/health`, o estado do
WhatsApp (Evolution), o poller do Telegram e o Windmill. Se o WhatsApp estiver desconectado, o resumo
diz como gerar o QR. Saída: `0` tudo certo, `2` subiu com avisos, `1` falha (pré-requisito faltando
ou `compose up` falhou). É idempotente.

**Depois de um reboot:** os serviços têm `restart: unless-stopped`, então voltam sozinhos, **exceto**
se a stack foi parada com `make down` antes (parada manual fica parada). Nesse caso, rode
`./scripts/evi-start`. Para subir a stack sempre no boot (opcional; precisa de
`loginctl enable-linger $USER`, já ativo neste PC):

```bash
cp scripts/systemd/evi-stack.service ~/.config/systemd/user/ \
  && systemctl --user daemon-reload && systemctl --user enable evi-stack.service
```

Desinstalar: `systemctl --user disable evi-stack.service`. O `make down` continua desligando a stack e o
watchdog; o próximo boot só a sobe de novo se esse serviço estiver habilitado.

## Busca na conversa (`search_whatsapp_conversation`)

Pergunta como "tem algo sobre o Marcelo na conversa com a Lígia?" usa a ferramenta `search_whatsapp_conversation`
(contato, termo, dias, limite), que procura **na timeline local** do contato: sem LLM extra, sem Evolution, sem escrever nada.

- **O que é buscado**: o texto guardado de cada mensagem (só os primeiros ~400–500 caracteres, o limite do
  `text_preview`), sem acento e sem diferenciar maiúsculas; todas as palavras do termo na mesma mensagem; o prefixo
  `[eu]`/`[Nome]` não entra na busca; mensagens de grupo gravadas na conversa direta são ignoradas.
- **Limites**: só conversas diretas; termo até 100 caracteres; no máximo 20 acertos; resposta até 3000 caracteres
  ("mostrando N de M"); contexto de uma mensagem antes e depois.
- **Privacidade**: se você mandou "para de ler <nome>", a busca responde que a leitura está desligada e não mostra
  nada; se a política não puder ser verificada, também recusa. Texto de terceiros vai delimitado.
- **Sem histórico local**: a resposta oferece buscar na Evolution ("aprenda sobre <nome>"), mas nunca faz isso sozinha.
- **Medição**: o relatório semanal ganha a seção "Busca na conversa" (usos, % `hit`/`no_history`/`policy_blocked`, p95).

## Validação das respostas

Depois de cada resposta, o validador confere afirmações contra as tools do turno (`action_without_tool`, `unsourced_date`, `unsourced_number`).

- **Modo** (`EVI_ANSWER_VALIDATION`): `shadow` é o padrão (só registra em `turn_log.validation`, não muda a resposta). O `rewrite` fica desligado: só ligar depois de ≥ 14 dias em shadow com falso positivo ≤ 5 %, medido por auditoria manual de até 40 turnos sinalizados.
- **Juiz amostral** (`EVI_ANSWER_JUDGE_RATE`): vem **DESLIGADO**. Para ligar, defina `EVI_ANSWER_JUDGE_RATE=0.1` (ou outro valor entre 0 e 1) no `.env`; ausente ou inválido = desligado. Custo aproximado de ~US$ 0,002 por julgamento, observado no llm-eval. Ao ligar, trechos das saídas das tools do turno (e-mail, agenda, contatos de terceiros) vão ao OpenRouter com `zdr`/`data_collection=deny`, truncados e com segredos redigidos. Nota 1–5 em fundamentação, correção, completude e clareza, via OpenRouter com `zdr`; roda só abaixo de 50 % do teto diário de LLM. As notas servem só para métricas, nada decide com elas.
- **Relatório semanal**, seção "Validação das respostas": turnos checados, % com flag e por tipo, reescritos, notas do juiz (média e % de turnos com nota mínima < 4) e reações 👍/👎 nos turnos sinalizados (flag sem 👎 sugere falso positivo). Só agregados. Para auditar, abra os turnos sinalizados em "Turnos para revisar".
- **Planilha cega**: `llm-eval label-sheet` e `llm-eval kappa` medem a concordância entre rótulos humanos e o juiz (ver [`docs/testing.md`](testing.md)).
- **Limites**: falsos positivos esperados (voz passiva descritiva, recordar um turno anterior, frações); as taxas de `unsourced_*` não são taxa de alucinação; nota do juiz não é verdade.

## Estudos (`evi-study-calendar`)

Grade em CSV pelo Telegram, agenda secundária "Estudos" e material de aula. Não usa LLM.

1. **Criar a agenda**: no Google Calendar, crie uma agenda chamada "Estudos". O escopo OAuth (`calendar.events`) não lista agendas, então ela é escolhida por ID.
2. **`.env`**: copie o ID da agenda (Configurações → Integrar agenda, `…@group.calendar.google.com`) para `EVI_STUDY_CALENDAR_ID`. `primary` e o `WINDMILL_CALENDAR_ID` são recusados. Sem a variável, `/grade` mostra o relatório mas publicar é recusado com a explicação.
3. **Windmill**: implante os scripts `update_event` e `delete_event` (`scripts/wmill-sync.sh`) e defina `WINDMILL_WEBHOOK_UPDATE_EVENT` e `WINDMILL_WEBHOOK_DELETE_EVENT` (exemplos em `.env.example`). Sem isso, publicar/remover falham com "script não implantado".
4. **Rebuild do `agent-api`**: `python-docx` e `python-pptx` entraram em `requirements.txt`; `docker compose up -d --build agent-api`.
5. **Usar**: envie o `.csv` no Telegram (`/grade modelo` devolve o exemplo) e confirme com ✅. Material: envie o documento ou a foto (legenda opcional `disciplina [DD/MM] [tipo]`) e confirme a associação.
6. **Reindexar**: se o embedding (Ollama) estava fora, o material fica guardado e marcado `sem_indice` em `study_material`; com o Ollama de volta, reindexe com `study.reindex_pending()` (no `agent-api`: `docker compose exec agent-api python -c "from services import study; print(study.reindex_pending())"`). Ainda não há agendador para isso. Nada é descartado.
7. **Backup**: `watched_folders/estudos` entra como `estudos.tar.gpg` (ver "Backup e restauração").

**Limites**: arquivos acima de 20 MB não vêm pelo Telegram (use a pasta); publicar tem no máximo 40 itens por confirmação (reenvie o `.csv` para o resto); confirmações de publicar/remover expiram em 24 h e as de material em 30 dias; choques só dentro da grade, sem consultar a agenda real; se a resposta do Google der timeout, confira a agenda "Estudos" antes de reenviar.

## Identidade dos contatos (`scripts/evi-contacts`)

`whatsapp_contacts` guarda, por JID, o tipo (`kind`: pessoa, grupo, `@lid`, outro), o telefone validado
(`phone_e164`, único por pessoa, 9º dígito brasileiro normalizado), os nomes para busca (`name_norm`) e o
marcador de duplicado (`dup_of`).

```bash
./scripts/evi-contacts audit          # ensaio: só relata (contagens por tipo, grupos a limpar, pares duplicados)
./scripts/evi-contacts apply --yes    # grava, numa transação, com LOCK da tabela
```

- Rode `apply --yes` **uma vez logo depois do deploy** que traz a identidade (preenche `kind`/`phone_e164`/
  `name_norm` das linhas antigas; é idempotente). Antes disso a busca por nome cai no caminho antigo.
- `apply` cria um backup por execução, `whatsapp_contacts_pre_identity_<data>`. Ele contém nomes de contatos
  (dado sensível) e **nada o apaga**: quando não precisar mais, `DROP TABLE <nome>;` no Postgres.
- Número parecido em outro JID (por exemplo, com e sem o 9º dígito) vira uma linha `dup_of`. No Telegram,
  `/contatos duplicados` lista os pares, você escolhe o número e confirma com ✅: a conversa do descartado
  passa para o mantido, a política mais restritiva vale e o JID antigo vira alias. O diretório do descartado
  fica como `<dir>.merged-<data>` (backup transitório; "apagar o que já guardei" também o remove).

## Watchdog (`scripts/evi-watchdog`)

Roda **fora** do EVI (timer de usuário do systemd, a cada minuto). Faz `GET /health`
(timeout 10 s); erro HTTP, timeout ou `status: "down"` é falha (`degraded` não é).
Na 2ª falha seguida envia **um** alerta no Telegram ("⚠️ EVI fora do ar desde HH:MM — motivo");
quando o health volta depois de alertar, envia **uma** mensagem "✅ EVI voltou (fora por N min)".

Também vigia a **sessão do WhatsApp**: `GET /instance/connectionState/<instância>` na Evolution
(timeout 5 s, header `apikey`); estado diferente de `open` ou Evolution inalcançável é falha.
Na 2ª falha seguida envia **um** alerta ("📵 WhatsApp desconectado desde HH:MM … Gere o QR em
http://localhost:8082/manager") e, quando volta a `open` depois de alertar, **uma** mensagem
"✅ WhatsApp reconectado.". É independente do health do agente (estado `wa_*` no mesmo arquivo;
os dois alertas podem sair na mesma execução). Sem `EVOLUTION_API_KEY` ou com
`EVI_SOURCE_ALERTS_ENABLED=false` a checagem é pulada em silêncio.

Configuração (opcional):

| Env | Default |
|---|---|
| `EVI_WATCHDOG_URL` | `http://127.0.0.1:8002/health` (porta publicada do `agent-api`) |
| `EVI_WATCHDOG_TIMEOUT` | `10` (segundos) |
| `TELEGRAM_API_BASE` | `https://api.telegram.org` |
| `EVI_WATCHDOG_EVOLUTION_URL` | `http://127.0.0.1:8082` |
| `EVI_WATCHDOG_ENV_FILE` | `.env` do repo (útil em testes) |

`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `EVOLUTION_API_KEY`, `EVOLUTION_INSTANCE_NAME`
(default `evi`) e `EVI_SOURCE_ALERTS_ENABLED` vêm do ambiente ou, se ausentes, **somente**
dessas linhas do `.env` do repo (o arquivo nunca é "sourced"; token e API key nunca são impressos).
Estado: `${XDG_STATE_HOME:-~/.local/state}/evi-watchdog/state`.

### Instalar (ação do usuário)

```bash
cd ~/Projects/EVI   # as units assumem o repo em ~/Projects/EVI (edite ExecStart se não for)
mkdir -p ~/.config/systemd/user && cp scripts/systemd/evi-watchdog.* ~/.config/systemd/user/ \
  && systemctl --user daemon-reload && systemctl --user enable --now evi-watchdog.timer
systemctl --user list-timers evi-watchdog.timer
journalctl --user -u evi-watchdog.service -n 20
```

Desinstalar: `systemctl --user disable --now evi-watchdog.timer`.

Quem já instalou **não precisa reinstalar** para a checagem do WhatsApp: a unit executa o mesmo
`scripts/evi-watchdog`, então a próxima execução (1 min) já a inclui.

### Testar

```bash
scripts/evi-watchdog --dry-run   # imprime a decisão (ok / fail N / would alert / would send recovery, e "whatsapp ok / whatsapp fail N"); não envia nem grava estado
EVI_SOURCE_ALERTS_ENABLED=false scripts/evi-watchdog --dry-run   # só o health do agente
```

Teste induzido: `docker compose stop agent-api`, esperar ~2 min (chega o alerta, uma vez),
`docker compose start agent-api` (chega "voltou", uma vez).

## Backup e restauração (`scripts/evi-backup`)

Backup diário **cifrado** (GPG, chave pública) do estado do EVI. Só roda com destinatário configurado;
nunca grava dump em texto puro em disco (`pg_dump | gpg > arquivo.gpg`).

**Entra** (em `data/backups/daily/AAAAMMDD-HHMM/`, diretório 0700, arquivos 0600, mais `MANIFEST.json`):
`evidb.dump.gpg` (banco do agente **e** as tabelas do Evolution — não existe banco `evolution`),
`windmill.dump.gpg`, `globals.sql.gpg` (papéis do Postgres), `contact_memory.tar.gpg` e `workspace.tar.gpg`
(`data/contact_memory` e `EVI_WORKSPACE`, tarados **dentro** do `agent-api`) e `env.gpg` (o `.env`).
`estudos.tar.gpg` (`watched_folders/estudos`, os materiais de estudo) entra **só quando** o diretório existe e
tem ao menos um arquivo; sem ele o backup segue normal e o manifesto não o lista (a verificação o trata como
opcional: presente no manifesto → confere SHA/tamanho/entradas do tar).
**Fica de fora**: o resto de `watched_folders/`, `logs/`, `data/payload_shapes`, Qdrant, Neo4j e `data/backups/`.
Retenção: 7 diários + 1 por semana (domingo) das últimas 4. Recusa começar com menos de 2 GB livres; falha em
qualquer parte não promove o diretório (`.partial`) e não apaga nada.

### Configurar (ação do usuário)

1. Criar a chave (uma vez) e exportar a **pública**:

   ```bash
   gpg --quick-gen-key "EVI Backup <voce@exemplo.com>" rsa4096 encrypt never
   gpg --list-keys --keyid-format long          # anote o fingerprint
   ```

2. Guardar a chave **PRIVADA fora da máquina** (gerenciador de senhas ou pendrive) e depois removê-la do
   host: `gpg --export-secret-keys --armor <fingerprint> > evi-backup-private.asc` (guarde o arquivo fora e
   apague a cópia local), `gpg --delete-secret-keys <fingerprint>`. No host fica **só a pública**. Sem a
   privada **não há como restaurar** nada.
3. No `.env` (o script lê só estas chaves; valores nunca são impressos):

   | Variável | Significado |
   |---|---|
   | `EVI_BACKUP_GPG_RECIPIENT` | fingerprint/e-mail da chave pública. **Vazio = backup desligado** (recusa rodar) |
   | `EVI_BACKUP_DIR` | destino local (default `data/backups/daily`) |
   | `EVI_BACKUP_EXTRA_DIR` | segundo destino opcional (`rsync`, mesma retenção). Disco externo precisa estar **montado e o diretório já existir**; ausente → aviso e `extra_ok=false`, o backup local não falha |
   | `EVI_BACKUP_TIMEOUT` | segundos por estágio do pipeline/rsync (default 1800) |

4. Instalar os timers de usuário (diário 03:30; verificação semanal domingo 05:30; linger do `loginctl` já ativo):

   ```bash
   cd ~/Projects/EVI
   mkdir -p ~/.config/systemd/user && cp scripts/systemd/evi-backup*.{service,timer} ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now evi-backup.timer evi-backup-verify.timer
   systemctl --user list-timers 'evi-backup*'
   ```

   Desinstalar: `systemctl --user disable --now evi-backup.timer evi-backup-verify.timer`.

### Rodar à mão

```bash
./scripts/evi-backup --dry-run   # imprime o plano; não executa
./scripts/evi-backup             # backup agora
./scripts/evi-backup --verify    # integridade do mais recente (SHA-256, destinatário, tamanhos)
```

`--verify` sem chave privada prova **integridade**, não restauração. Estado em
`~/.local/state/evi/backup.json` (`last_ok_at`, `last_verify_ok_at`, `last_error`); `make status` mostra a idade
do último backup.

### Restaurar (precisa da chave privada)

Importe a privada só para restaurar (`gpg --import evi-backup-private.asc`) e remova depois. Use o diretório do
backup escolhido (`D=data/backups/daily/AAAAMMDD-HHMM`; `set -a; . ./.env; set +a` para `POSTGRES_USER`).

1. **Pare o agent-api** durante toda a restauração: `docker compose stop agent-api`.
2. **Globals primeiro** (papéis; o Windmill depende deles; erros de "role já existe" são esperados):

   ```bash
   gpg -d $D/globals.sql.gpg | docker compose exec -T postgres psql -U "$POSTGRES_USER" -d postgres
   ```

3. Bancos:

   ```bash
   gpg -d $D/evidb.dump.gpg   | docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d evidb   --clean --if-exists
   gpg -d $D/windmill.dump.gpg | docker compose exec -T postgres pg_restore -U "$POSTGRES_USER" -d windmill --clean --if-exists
   ```

4. Arquivos (tars cujo conteúdo é o diretório; extraia pelo container, que tem os volumes montados):

   ```bash
   docker compose up -d agent-api
   gpg -d $D/contact_memory.tar.gpg | docker compose exec -T agent-api tar -C /data -xf -
   gpg -d $D/workspace.tar.gpg      | docker compose exec -T agent-api tar -C /workspace -xf -
   # só se o backup tiver estudos.tar.gpg:
   gpg -d $D/estudos.tar.gpg        | docker compose exec -T agent-api tar -C /watched_folders -xf -
   ```

   (`contact_memory.tar` guarda o subdiretório `contact_memory/`, por isso a extração é em `-C /data`; `workspace.tar` guarda o conteúdo direto, extraído em `/workspace`; `estudos.tar` guarda o subdiretório `estudos/` (criado com `-C /watched_folders estudos`), por isso a extração é em `-C /watched_folders`.)
5. `.env`: `gpg -d $D/env.gpg > .env.restored && chmod 600 .env.restored`, confira e mova para `.env`.
6. `docker compose up -d` e `make status`.

### Teste de restauração completo (mensal)

```bash
./scripts/evi-backup --verify --verify-key <arquivo-da-privada>
```

A chave informada deve estar **sem senha** nessa execução (exporte uma cópia temporária sem passphrase, use e
**apague**). O script importa em `GNUPGHOME` temporário (tmpfs de usuário quando existe), restaura `evidb` e
`windmill` num container descartável (`--network none`, tmpfs, 512 MB), compara contagens com o manifesto e
confere tars e `.env`. A chave nunca é instalada.

### Alerta do watchdog

O `scripts/evi-watchdog` lê `backup.json` e manda **um** alerta no Telegram se o último backup tem mais de
**36 h** ou se a última verificação falhou, e **um** "✅ backup normalizado" quando volta ao normal. Verify
falho **persiste** mesmo com backups novos até a próxima verificação semanal passar. `backup.json` ausente =
silêncio (backup nunca ativado). Host desligado ou `make down` = o watchdog não roda, **sem alerta**: lacuna
aceita.

### Limites declarados

- Integridade sem assinatura: sem a privada, o `MANIFEST.json` em claro e o destinatário configurado são a
  referência; trocar arquivos **e** manifesto por outros cifrados para a mesma chave não é detectável.
- `SIGKILL` durante `--verify-key` deixa o `GNUPGHOME` temporário em `$XDG_RUNTIME_DIR` (ou `/tmp`):
  apague `evi-verify-gpg-*` à mão. (SIGTERM/SIGHUP limpam.)
- **Cópias antigas em texto puro** em `data/backups/` (cópias do `.env`, JSON de contatos e a tabela
  `whatsapp_contacts_pre_identity_*` no Postgres) **não fazem parte do backup cifrado** e não são tocadas:
  cifre (`gpg -e -r <chave>`) ou apague. A tabela `pre_identity` entra nos dumps como qualquer outra.

## Jobs do Windmill e o worker único

O Windmill roda com **um único worker**. Um job agendado que dispara um endpoint do agente e
espera a resposta ocupa esse worker; se o endpoint chamar de volta o Windmill
(`run_wait_result`), ele nunca consegue um worker livre e dá timeout (deadlock). Por isso
`/jobs/probe` e `/jobs/briefing` rodam em background (`services/background_jobs.py`) e
respondem `{"status": "accepted"}` na hora; uma segunda chamada concorrente recebe
`already_running`. Para teste manual/CLI use `?wait=true` (executa inline e devolve o resultado).
Regra geral: job que chama de volta o Windmill não pode segurar o worker.

## Chave da API

O `agent-api` só escuta em `127.0.0.1:8002` e exige `X-Api-Key` (`EVI_API_KEY` do `.env`).
O watchdog usa `/health`, que é público. Rotação da chave e pendências:
[`security.md`](security.md).
