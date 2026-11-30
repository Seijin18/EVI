## Context

Consumidor inicial: `notify.py` do orquestrador do dia, que roda no host e alcança o `agent-api` em
`127.0.0.1:8002` com a `EVI_API_KEY` do `.env`. Quando a EVI está parada (modo jogo), o orquestrador
continua a falar direto com o Telegram. Esse fallback fica no cliente, fora deste repositório.

## Decisions

1. **Reusar `send_telegram_message`** (`services/telegram_notify.py`). Ele já remove marcadores
   `«externo:…»`, trata a recusa de formatação e devolve `SendResult` com motivo e `message_id`.
   Não se passa `parse_mode`: o texto vai cru, para que o chamador não injete HTML.
2. **Sem LLM e sem turno.** O texto não entra em `session_memory`, `turn_log` nem prompt. Assim,
   ninguém consegue injetar instruções na EVI por esta rota, e ela não interfere no chat.
3. **Limite em memória, por `source`.** Janela deslizante de 60 min num `deque` por origem,
   protegido por `threading.Lock`. O processo é único (uvicorn sem workers), então o limite em
   memória basta. Reiniciar o processo zera a janela, o que é aceitável para um limite contra laço
   acidental. A tentativa recusada com 429 não conta na janela; a tentativa que falhou no
   Telegram conta, para que um laço contra um Telegram fora do ar também seja contido.
4. **Log sem conteúdo.** `notify.jsonl` guarda `ts`, `source`, `chars`, `delivered`, `reason` e
   `status`. O texto pode citar terceiros (nome de cliente numa tarefa), e o KPI só precisa
   da contagem.
5. **Códigos HTTP distintos** (422 / 429 / 502 / 503), para o cliente decidir quando cair no
   fallback (502/503 e erro de conexão) e quando não insistir (422/429).

## Por que não há cenário de simulação

A regra de tasks pede um cenário `evi-sim` para comportamento de chat. Esta rota não tem turno nem
LLM, e o simulador só dirige Telegram, WhatsApp e `jobs` fixos. Acrescentar ao simulador um tipo de
passo HTTP seria maior que o próprio change. A cobertura fica em testes de unidade com
`TestClient` e com o envio ao Telegram simulado (SCN-NOTIFY-01 a 04), mais o smoke do container.

## RAM / containers

Nenhum container novo. O estado é um `deque` de no máximo 20 timestamps por origem.

## Risks

- Quem tem a `EVI_API_KEY` pode mandar mensagens ao usuário. É o mesmo poder que `/run-task` já
  dá (qualquer tool), e o limite por origem contém laços. Ver §14 do modelo de ameaças.
- Um chamador pode trocar o `source` para contornar o limite. Isso é aceito: o limite protege contra
  acidente, não contra quem já tem a chave.

## Out of scope

Ver `proposal.md`.
