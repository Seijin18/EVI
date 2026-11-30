## Why

Prioridade de produto: a EVI chega até o usuário pelo Telegram (`config.yaml`, direção de 2026-10-10).
O usuário passou a usar um **orquestrador do dia** local (`C:\Projetos\orquestrador`) que acompanha
várias sessões de trabalho em paralelo e precisa avisá-lo quando uma tarefa trava ou espera uma
decisão. Hoje esse orquestrador chama a API do Telegram direto com o token do bot da EVI. Com isso,
o aviso não passa pela EVI: não tem limite, não tem registro e duplica o código de envio.
Este change dá à EVI uma rota única e autenticada para ferramentas locais pedirem um aviso ao
usuário, sem LLM.

## What Changes

- **`POST /notify`** (`X-Api-Key`): corpo `{"text": str, "source": str}`. Entrega no chat do usuário
  no Telegram (`TELEGRAM_CHAT_ID`) como `🔔 <source>` + texto. Sem LLM, sem turno de chat, sem
  escrita na memória da sessão.
- **Validação**: `text` de 1 a 1000 caracteres depois do `strip`; `source` é um slug
  `[a-z0-9-]`, até 32 caracteres, com padrão `externo`. Fora disso a rota responde 422.
- **Limite por origem**: até `EVI_NOTIFY_RATE_PER_HOUR` avisos por `source` em 60 minutos
  (padrão 20). Acima disso a rota responde 429 e nada é enviado.
- **Registro**: uma linha em `logs/notify.jsonl` com hora, origem, tamanho, entregue e motivo.
  O texto não é registrado.
- **Resposta**: 200 `{delivered: true, message_id}`; 503 sem Telegram configurado; 502 quando o
  Telegram recusa a mensagem ou não responde.

## Impact

Novo: `agent/services/external_notify.py`, `tests/unit/test_external_notify.py`. Alterado:
`agent/main.py` (rota), `.env.example`, `docs/security/threat-model.md`, `docs/security/findings.md`.
Spec: `agent-api`. Sem container novo, **sem LLM**, sem tabela nova.

## Validação em uso real

Janela de 7 dias com o orquestrador usando a rota: ≥ 95 % das chamadas com `delivered: true` em
`logs/notify.jsonl`, e nenhum 429 em uso normal (no máximo um por dia).

## Out of scope

- Botões, respostas e ações a partir do aviso (ver `evi-approval-inbox`).
- Entrega no WhatsApp (o canal de controle é o número pessoal; avisos ficam no Telegram).
- Os avisos entrarem no briefing ou no relatório semanal.
- Persistir os avisos no Postgres.
