## Why

Prioridade de produto: privacidade e segurança do conteúdo de terceiros (`config.yaml`: "data, never
instruction"). O orquestrador do dia (`C:\Projetos\orquestrador`) usa a EVI por um servidor MCP
local que chama `/run-task`. Hoje ele lê texto do WhatsApp, e esse texto entra no contexto de um
Claude que tem shell e abre sessões. Os marcadores `«externo»` reduzem o risco, mas não impedem que
uma mensagem enviese a sessão. O usuário decidiu que o orquestrador **não lê o WhatsApp**: recebe só
fatos montados por código, e o conteúdo vai para o usuário no Telegram (avaliação em
`orquestrador/docs/whatsapp-isolamento.md`). A revisão também achou três pontos na EVI: o nome do
contato sai sem marcador nas pendências (E6), `/run-task` devolve a exceção no 500 (E2) e não deixa
registro (E3).

## What Changes

- **`GET /whatsapp/pending`** (`X-Api-Key`): JSON de quem espera resposta, montado por código e sem
  LLM. Traz referência opaca, horas de espera e o nome **só quando o usuário o salvou**. Não traz
  prévia nem `pushName`.
- **`POST /whatsapp/deliver`** (`X-Api-Key`): entrega ao usuário, no Telegram, as mensagens de uma
  conversa (por referência ou nome) ou o resumo do período. Quem chama recebe só um recibo com
  contagens. Respeita "para de ler"; texto longo vai como `.txt`; tem limite por hora.
- **E6**: o nome do contato nas pendências passa por `sanitize_contact_name`.
- **E2**: o 500 de `/run-task` passa a ter mensagem fixa, e a exceção fica no log.
- **E3**: `/run-task` e as rotas novas registram uma linha em `api_tools.jsonl`, sem valores.

## Impact

Novos:
- `agent/services/whatsapp_facts.py`
- `agent/services/whatsapp_delivery.py`
- `agent/services/api_audit.py`
- testes unitários

Alterados:
- `agent/main.py`
- `agent/services/reply_debts.py`
- `.env.example`
- `docs/security/*`

Specs `agent-api` e `messaging-whatsapp`. Sem container novo nem tabela nova. A única chamada de LLM
é a do modo `resumo`, que usa o `summarize_whatsapp` já existente, com cache de 10 minutos.

## Validação em uso real

Janela de 7 dias com o orquestrador usando as rotas novas:
- ≥ 95 % das entregas com `delivered: true` em `api_tools.jsonl`;
- nenhuma chamada do orquestrador às ferramentas de leitura de texto do WhatsApp (`/run-task` com
  `list_recent_whatsapp_messages`, `summarize_whatsapp_messages`, `search_whatsapp_conversation`,
  `get_whatsapp_contact_info` ou `list_reply_debts`).

## Out of scope

- Mudar o que a EVI mostra no Telegram, exceto o nome sanitizado nas pendências.
- Restringir `/run-task` por canal ou lista de ferramentas (E1, aceito).
- Resumo por contato feito pelo LLM (o modo `mensagens` entrega o texto cru).
- Agenda e tarefas estruturadas.
