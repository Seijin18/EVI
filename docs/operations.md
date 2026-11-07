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
