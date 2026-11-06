## Why

Em 06/11 a busca de contato falhou numa conversa real ("Lígia" → 0 resultados; "Ligia" → 5, quatro deles
grupos com o mesmo rótulo), o agente pediu para o usuário escolher entre nomes idênticos e não respondeu.
A causa de **latência** (42 s por busca) e de **acento** foi corrigida como bug; a causa estrutural continua:

- `whatsapp_contacts` já é a tabela relacional, mas **não tem identidade**: `phone` é derivado do JID
  (em grupo vira lixo, ex. `55119826776231596329027`; 1284 de 1584 linhas sem telefone útil), não há tipo
  (pessoa × grupo) e o rótulo de pessoa pode ser gravado em JID de grupo (`…-1450545524@g.us` com
  `display_name = "Ligia Matsuda"`).
- A busca é feita em Python varrendo todas as linhas a cada chamada, comparando só strings.
- Não há validação do número: variantes do 9º dígito brasileiro (`5512 9xxxxxxxx` × `5512 xxxxxxxx`) e
  `@lid` podem virar dois contatos da mesma pessoa.

## What Changes

- Colunas em `whatsapp_contacts`: `kind` (`person` | `group` | `lid` | `other`, derivado do sufixo do JID),
  `phone_e164` (número validado e normalizado; `NULL` para grupo/`lid` sem par) e `name_norm`
  (nomes e apelidos sem acento/caixa, para busca).
- **Validador de telefone** determinístico (sem dependência nova): 8–15 dígitos, DDI conhecido, regra do 9º
  dígito do Brasil, remove `+`, espaços e `0` de tronco. Resultado único `phone_e164` por pessoa.
- Índice único parcial em `phone_e164` para `kind='person'`: o mesmo número não vira dois contatos;
  tentativa de duplicar **funde** (reaproveita `contact_identity.merge_timelines`) em vez de criar.
- Busca de contato passa a ser **uma consulta SQL** (nome normalizado, apelido, telefone), pessoa antes de
  grupo; grupo só entra quando a consulta nomeia um grupo ou nada de pessoa casa.
- Migração idempotente: classifica `kind`, calcula `phone_e164`, **limpa `phone` de grupo**, remove
  `display_name` de pessoa gravado em grupo (preservando o rótulo do WhatsApp) e produz um relatório
  (`./scripts/evi-contacts audit`: inválidos, quase-duplicados por 9º dígito, grupos com nome de pessoa).
- Comando determinístico `/contatos duplicados` no Telegram: lista pares candidatos; fundir exige "sim".

## Impact

Alterado: `agent/db.py`, `agent/services/contact_registry.py`, `agent/services/contact_filesystem.py`,
`agent/services/contact_identity.py`, `agent/services/evolution_discovery.py`, `agent/tools/contact_tool.py`,
`agent/services/chat_commands.py`. Novo: `agent/services/phone_identity.py`, `scripts/evi-contacts`.
Specs: `messaging-whatsapp`. Sem container novo; **sem LLM**.

## Ordem

Depois de `evi-contact-policy` (ativo): ambos mexem em `whatsapp_contacts`/`db.py`, e a política precisa do
JID canônico e do tipo (`kind`) que este change estabelece — implementar este logo após, ou antes se o
usuário preferir inverter a ordem (a política passaria a usar `kind` em vez de reconhecer `@g.us` por sufixo).

## Validação em uso real

Janela de 7 dias: busca por nome de pessoa devolve o chat direto em 100 % dos casos em que ele existe;
0 pergunta de desambiguação entre grupo e pessoa; p95 da busca < 300 ms; 0 pares de contatos com o mesmo
`phone_e164`.

## Out of scope

- Fusão automática sem confirmação.
- Enriquecer contatos pela agenda do Google (`gcontacts`).
- Busca de **conteúdo** dentro da conversa (change à parte: `search_whatsapp_conversation`).
