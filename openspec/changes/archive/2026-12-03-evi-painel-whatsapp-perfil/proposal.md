## Why

Prioridade de produto: pendências de resposta no WhatsApp. O painel local do Windows (`painel/`) lista
quem espera resposta, mas contatos sem nome salvo aparecem como "sem nome salvo" porque
`/whatsapp/pending` omite o `pushName` de propósito: a rota alimenta o MCP do orquestrador, cujo
modelo não pode ler texto de terceiros (evi-whatsapp-isolation). O painel não tem LLM: mostra o dado
direto ao usuário, que precisa do nome do perfil (`~Nome`, como o próprio WhatsApp) para reconhecer
o contato.

## What Changes

- **`GET /painel/whatsapp/pending`**: as mesmas pendências, mais `perfil` (nome do perfil saneado, só
  sem nome salvo) e `numero` (mascarado, `+55 11 •••• 4127`). Exige `X-Api-Key` **e** `X-Painel-Key`
  (`EVI_PAINEL_KEY`); sem `EVI_PAINEL_KEY` a rota responde 404. Montada por código, sem LLM.
- `/whatsapp/pending` não muda: o MCP do orquestrador continua sem nome de perfil e sem número.
- O painel passa a viver no repositório, em `painel/`, e mostra `~Nome` marcado como conteúdo de
  terceiros.

## Impact

Alterados: `agent/auth.py`, `agent/main.py`, `agent/services/whatsapp_facts.py`, `.env.example`,
`docs/security/*`, testes unitários. Spec `agent-api`. Sem container, porta nem tabela novos.
Nenhuma chamada de LLM.

## Validação em uso real

Janela de 7 dias: em `api_tools.jsonl`, ≥ 95 % das chamadas a `/painel/whatsapp/pending` com 200 e
nenhuma chamada a essa rota fora do ritmo do painel (no máximo 1 a cada 5 min, fora o "atualizar").

## Out of scope

- Salvar o nome do contato pelo painel (o "salvar nome" do protótipo).
- Mostrar o nome do perfil no Telegram, no briefing ou em qualquer rota que um LLM leia.
- Mudar `/whatsapp/pending` ou o MCP do orquestrador.
