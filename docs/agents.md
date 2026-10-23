# Agentes — papéis, modelos e geração

Os papéis de agente do EVI são definidos **uma vez** e gerados para cada host. Nenhum
arquivo em `.github/agents/` ou `.claude/agents/` é editado à mão.

```
.agents/roles.yaml          papel → tier → modelo, e papel → capacidades → tools
.agents/roles/<papel>.md    instruções do papel (o corpo)
        │
        │  ./scripts/evi-agents
        ▼
.github/agents/<papel>.agent.md    VS Code Copilot
.claude/agents/<papel>.md          Claude Code
```

## Papéis

| Papel | Tier | Faz | Não faz |
|---|---|---|---|
| `planner` | deep | `proposal.md`, `design.md`, `tasks.md`, spec delta | código de produto, testes, commit |
| `coder` | standard | código + testes de **uma** task, até o `Verify:` passar | marcar task, commitar, mudar o plano |
| `reviewer` | deep | revisão de correção/segurança do diff | editar arquivos |
| `committer` | fast | `git add` dos paths exatos + um commit local | decidir o que entra, `push` |
| `explorer` | fast | localizar código (`path:linha — frase`) | julgar corretude, editar |
| `test-runner` | fast | rodar `Verify:`/gates e resumir | corrigir falha |

O **orquestrador** é a sessão principal (você), não um subagente: ela decide a ordem,
monta o briefing de cada task, julga divergências de design e **decide o que entra em
cada commit** — o `committer` só executa. Ver
[`implement-change.md`](../.claude/commands/implement-change.md) e
[`run-queue.md`](../.claude/commands/run-queue.md).

## Tiers e modelos

Um tier é uma **classe de trabalho**, não um modelo. Trocar de modelo é editar uma
linha em `.agents/roles.yaml` e regenerar.

| Tier | Trabalho | Claude Code | VS Code Copilot |
|---|---|---|---|
| `deep` | julgamento: planejar, desenhar, revisar | `opus` | `openrouter/OpenRouter/anthropic/claude-opus-5` |
| `standard` | implementar: código e testes de uma task | `sonnet` | `openrouter/OpenRouter/anthropic/claude-sonnet-5` |
| `fast` | mecânico: localizar, rodar, commitar | `haiku` | `openrouter/OpenRouter/deepseek/deepseek-v4.1-flash` |

O prefixo `openrouter/OpenRouter/` é a convenção do VS Code para modelos BYOK do
OpenRouter; o sufixo é o id do modelo no OpenRouter (`vendor/model`).

### Testar outro modelo

1. Edite o tier em `.agents/roles.yaml` (ex.: `standard.copilot`).
2. `./scripts/evi-agents`
3. Rode o mesmo change com o modelo novo e compare com o anterior.

Para um teste que não deve virar o padrão, use um tier temporário em vez de editar o
existente — assim o `git diff` mostra exatamente o que mudou.

## Uso

```bash
./scripts/evi-agents            # regenerar
./scripts/evi-agents --check    # falha se algum arquivo gerado estiver defasado (CI)
```

`--check` roda no CI (job `smoke`). Se você editar `.agents/` e esquecer de regenerar,
o CI fica vermelho com a lista de arquivos defasados.

## Adicionar um papel

1. Crie `.agents/roles/<papel>.md` com as instruções e o formato de retorno.
2. Adicione a entrada em `roles:` no `.agents/roles.yaml` (tier + capacidades +
   `description` com as frases-gatilho — é por ela que o orquestrador decide delegar).
3. `./scripts/evi-agents`

Se o papel precisar de uma ferramenta que ainda não está em `capabilities:`, adicione a
capacidade com o nome concreto em cada host.

## Remover um papel

Apague a entrada de `roles:` e rode `./scripts/evi-agents` — os arquivos gerados viram
órfãos e são removidos. Arquivos **sem** o cabeçalho de geração são preservados (o
script não apaga agente escrito à mão).
