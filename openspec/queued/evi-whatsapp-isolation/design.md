## Context

Consumidor: `mcp/evi_mcp.py` do orquestrador, no host, que chega ao `agent-api` em `127.0.0.1:8002`
com a `EVI_API_KEY`. O Claude do orquestrador tem shell, abre sessões e manda notificações, então
o conteúdo do WhatsApp não pode chegar até ele. É o padrão *dual LLM*:
- quem lê o conteúdo não confiável (a EVI, ou o próprio usuário) não age no orquestrador;
- quem age (o Claude) só vê referências e números.

## Decisions

1. **Rotas da API, não ferramentas do agente.** Ferramentas em `AVAILABLE_TOOLS` também iriam para
   o LangGraph e aumentariam o prompt do chat. As rotas são deterministas e só existem para
   clientes locais com a chave, como o `/notify`.

2. **Nome só quando é do usuário.** `contato` é o `display_name` do contato canônico, que vem de
   `name_source` `user`, `vcard` ou `agenda`, ou seja, da agenda do usuário ou de um nome que ele
   deu. Passa por `sanitize_contact_name`. Sem `display_name`, o nome é `null`: o `pushName` é
   escolhido pelo remetente e nunca sai nesta rota.

3. **Referência opaca e estável.** A referência é
   `"c" + HMAC-SHA256(chave, jid_canônico)[:10]`, com a chave derivada de `EVI_API_KEY`. Ela não
   revela o número e não exige estado. Sem `EVI_API_KEY`, que só acontece em desenvolvimento, a
   chave é aleatória por processo. Na entrega, a referência é resolvida contra as pendências
   atuais (`list_debts(limit=50)`). Fora delas, a resposta é 404 e o cliente lista de novo.

4. **Entrega por nome.** `contato` usa `resolve_contact_for_query(local_only=True)`, a mesma busca do
   `search_whatsapp_conversation`.
   - Com vários candidatos, a resposta é 409 só com a contagem: os rótulos poderiam ser `pushName`.
   - Grupo dá 422.
   - "Para de ler" dá 403, e política indisponível dá 503; nos dois casos nada é lido.
   - O portão é `_reading_state`, aplicado antes de qualquer leitura.

5. **Formato da entrega.**
   - Cabeçalho `📨 WhatsApp — <nome> (últimos N dias)`, em que o nome passa por
     `sanitize_contact_name`, porque o leitor é o usuário.
   - Linhas `dd/mm HH:MM quem: texto`, das mais antigas às mais novas, até 300 mensagens.
   - Até 3500 caracteres, vai como texto, sem `parse_mode` (`send_telegram_message` já remove
     marcadores). Acima disso, vai como `whatsapp-<ref>.txt` por `send_document`, que é o ".txt"
     da proposta do usuário, entregue a ele e não ao Claude.
   - O modo `resumo` envia o texto de `summarize_whatsapp(days=N)`, sem os marcadores.

6. **Recibo sem conteúdo.** A resposta traz `{delivered, mensagens, como: texto|arquivo, status}`.
   Não traz nome, trecho nem referência nova. No modo `resumo`, `mensagens` é `null`.

7. **Limite.** Reusa a janela de `external_notify`, com a origem fixa `whatsapp-entrega` e o mesmo
   `EVI_NOTIFY_RATE_PER_HOUR` (padrão 20/h). O 429 não conta.

8. **E2.** Mensagem fixa `"tool failed; see agent-api logs"` e `logger.exception` com o nome da
   ferramenta.

9. **E3.** É um arquivo `api_tools.jsonl`, e não o `turn_log`. O `turn_log` alimenta KPIs de chat e
   o juiz, e uma chamada direta não é turno. Cada linha traz `ts`, `route`, `tool` (só em
   `/run-task`), nomes dos parâmetros, `status`, `ms` e, na entrega, `modo`, `como` e `mensagens`.
   Valores não são registrados.

## Por que não há cenário de simulação

Como no `/notify`, não há turno nem LLM do chat. O simulador só dirige Telegram, WhatsApp e
`jobs`. A cobertura fica em testes de unidade com `TestClient`, timelines em diretório temporário
e envio simulado (SCN-ISO-01 a 08).

## LLM

Zero chamadas novas. O modo `resumo` chama o `summarize_whatsapp` existente, que faz no máximo 1
chamada e tem cache de 10 min por período. Ele só roda quando o usuário pede pelo orquestrador.

## RAM / containers

Nenhum container novo. Ao entregar, guarda no máximo 300 linhas de uma timeline.

## Risks

- O orquestrador ainda sabe **quem** espera resposta: nomes salvos pelo usuário e horas de espera.
  Isso é aceito, porque o nome vem do próprio usuário, e o viés possível é mínimo.
- Quem tem a chave pode mandar a si mesmo, no Telegram, conversas de contatos não bloqueados. É o
  mesmo poder que `/run-task` já dá; o limite por hora contém laços.
- Ninguém além do usuário recebe a entrega: o destino é sempre `TELEGRAM_CHAT_ID`, e a rota não
  aceita `chat_id`.

## Out of scope

- Restringir `/run-task` (E1).
- Resumo por contato feito pelo LLM.
- Entrega por WhatsApp ou e-mail.
- Botões na mensagem entregue.
