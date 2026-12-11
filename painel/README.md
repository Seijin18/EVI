# Painel EVI

App local que hospeda o painel da EVI neste PC. É um processo `pythonw` (sem console) com três
partes:

- **ícone na área de notificação** ("Painel EVI"): mostra o estado da EVI e tem o menu de controle;
- **servidor web** só em `127.0.0.1:8090`;
- **janela própria** (WebView2, título "Painel EVI"), que aparece na barra de tarefas e no Alt+Tab
  enquanto está aberta.

Nada roda em container e nada vai para a rede. Ao subir, o painel só lê: nenhuma ação de controle
roda sem um clique e uma confirmação do operador.

## Instalar

Python 3.10 (`py -3.10`). As versões ficam fixas em `requirements.txt`.

```powershell
cd C:\Projetos\EVI\painel
py -3.10 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

Se o pip falhar com `CERTIFICATE_VERIFY_FAILED` (o antivírus inspeciona HTTPS), exporte as raízes
do Windows para um `.pem` e passe `--cert <arquivo.pem>` ao pip.

## Ligar, ligar no login, desfazer e sair

| O quê | Como |
|---|---|
| Ligar | `.\iniciar.ps1`, a partir desta pasta. Sobe sem console e põe o ícone "Painel EVI" na área de notificação. Rodar de novo não cria outro ícone nem outro listener. |
| Ligar sozinho no login | `.\instalar-inicio.ps1` cria `Painel EVI.lnk` na pasta Inicializar (`[Environment]::GetFolderPath('Startup')`), apontando para `.venv\Scripts\pythonw.exe painel.pyw`. Não pede administrador. **Só com aprovação do operador.** |
| Desfazer o início automático | `.\remover-inicio.ps1` apaga o atalho. |
| Sair | Menu do ícone → **Sair**. Remove o ícone, fecha a janela e o servidor em até 5 s. Com uma ação em andamento, pede confirmação e não mata o processo filho: o `volta` ou o `restart` continua até o fim. |

Para conferir que saiu:

```powershell
Get-NetTCPConnection -LocalPort 8090 -State Listen          # nada
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*EVI\painel\painel.pyw*' }   # nada
```

No Windows 11, um ícone novo costuma ir para a área de ícones ocultos (^). Arraste-o para a barra
se quiser vê-lo sempre.

## Porta

`8090`, só em `127.0.0.1`. Muda com a variável `PAINEL_PORTA`
(`$env:PAINEL_PORTA = 8091; .\iniciar.ps1`). Uma segunda instância (em qualquer porta) encerra sem
criar ícone.

## Ícone

- **Forma:** o contorno de uma cabeça (orelhas, topete e queixo), em `painel\marca.py`.
  Traçado a partir de uma imagem de referência, para uso pessoal.
- **Janela e barra de tarefas:** o mesmo contorno em dourado num disco grafite (`logs\evi.ico`,
  gerado a cada início), com um AppUserModelID próprio para não aparecer como o Python. No topo da
  página o contorno também fica na cor de destaque do tema.
- **Cor:** a de um elemento. Folha (verde) com `/health` ok, raio (amarelo) com
  `degraded`, fogo (laranja) com `down` ou sem resposta, psíquico (lilás) no modo jogo
  (`modo-jogo.json` existe) e água (azul) com uma ação em andamento.
- **Saúde degradada é um aviso no status:** a dica, a linha "EVI" do menu e o bloco EVI mostram
  "⚠ degradada: <checks com falha>". A EVI continua contando como ligada e a ação oferecida
  continua sendo "Reiniciar a EVI".
- **Dica** (até 127 caracteres, sem nomes nem títulos): estado da EVI, modo jogo, quantos esperam
  resposta no WhatsApp e quantas missões precisam do operador.
- **Clique esquerdo:** abre o painel.
- **Menu:**
  - linhas de estado (não clicáveis): EVI, Modo jogo, WhatsApp: N esperando, Agenda: N eventos
    hoje, Missões: N precisam de você, Em andamento / Última ação (nome, hora, resultado);
  - ações: Abrir painel · o item de iniciar/reiniciar (rótulo da tabela abaixo) · Modo jogo
    (pausar a EVI) · Modo jogo total (fecha Docker e WSL) · Voltar do modo jogo · Atualizar · Sair.
  - "Voltar" só com o modo jogo ligado; "pausar" só com ele desligado; nenhuma ação de controle
    enquanto outra está em andamento.

## Janela

"Abrir painel" (ou um clique no ícone) mostra a janela "Painel EVI". Fechar no X só esconde; abrir
de novo reaproveita a mesma janela. Dois temas, escolhidos no topo da janela: **Lua** (escuro,
grafite e dourado) e **Toca** (café e caramelo). **Auto** segue o modo claro/escuro do Windows. A
escolha fica em `logs	ema.txt`, porque a janela roda em modo privado e não guarda nada.

Sete blocos, atualizados sem recarregar a página:

| Bloco | Conteúdo | Atualiza |
|---|---|---|
| EVI | `/health` e cada check; containers do projeto `evi` (nome e estado); requisições, turnos e latência média do `/metrics`; últimas 10 linhas do `api_tools.jsonl`; botão de iniciar/reiniciar | 15 s |
| Hoje | quem espera resposta no WhatsApp (nome salvo, ou `~Nome` do perfil e o número mascarado; há quanto tempo, ref), agenda do dia, tarefas abertas, lembretes pendentes; botão "atualizar" | 5 min |
| Dia do orquestrador | tarefas de `dias/<hoje>.md` (#, título, status, precisa de você) ou "sem registro hoje" | 30 s |
| Missões | uma linha por pasta (fase, status, spec, precisa de você), com link para uma página só de leitura com `spec.md`, `plano.md`, `perguntas.md` e o fim do `progresso.jsonl` | 30 s |
| Notificações | últimas 20 do `notify.jsonl` (hora, origem, caracteres, entregue, status) | 15 s |
| PC | modo jogo com os três botões; última verificação do monitor; últimos 10 eventos do `eventos.csv` ou "nenhum evento" | 15 s |
| Melhorias | número, título e status de cada proposta | 30 s |

Dia do orquestrador, Missões e Melhorias têm botões de filtro por status ("todos", "em aberto" e
um por status, com a contagem); Notificações filtra por origem. Os botões aparecem com 2 valores
diferentes ou mais; com mais de 8, ficam os 6 com mais linhas. A escolha vale até fechar o painel e
continua depois de cada atualização do bloco.

No bloco Hoje, quem espera resposta no WhatsApp vem primeiro (até 10 linhas e a contagem no título);
agenda, tarefas e lembretes mostram até 8 itens cada, com "+N a mais". Nomes salvos e de perfil
ficam isolados (`<bdi>`), para um nome da direita para a esquerda não inverter o número ao lado.

Com a EVI parada (ou `EVI_API_URL` numa porta fechada), a página responde em até 5 s; EVI e Hoje
mostram "EVI não respondeu" (ou "EVI pausada (modo jogo desde HH:MM)") e o botão "Iniciar a EVI".
Com o Docker parado, o bloco EVI mostra "Docker parado" e "Iniciar a EVI (abre o Docker)".

Texto de agenda e tarefas é escapado, sem markdown, e os trechos `«externo»` aparecem marcados
como conteúdo de terceiros. A página não carrega nada de fora do PC (CSS e JS são do projeto).

## Ações de controle e os comandos exatos

Cada ação pede confirmação: no ícone, uma caixa nativa Sim/Não que diz o que vai rodar; na janela,
uma etapa de confirmação na própria página. Depois do "Sim", o estado é reavaliado; se mudou, nada
roda e aparece "o estado da EVI mudou, tente de novo". Só uma ação roda por vez (o bloqueio vale
para todas, nos dois sentidos). O resultado (ok, ou falha com o código de saída) aparece no menu,
na janela e em `logs\painel.log`; a saída dos comandos vai para `logs\acoes.log`.

**Modo jogo** (o painel só chama o script, não o altera):

| Ação | Comando |
|---|---|
| Modo jogo (pausar a EVI) | `powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\Projetos\orquestrador\pc\modo-jogo.ps1 jogo` |
| Modo jogo total (fecha Docker e WSL) | `powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\Projetos\orquestrador\pc\modo-jogo.ps1 jogo -Total` |
| Voltar do modo jogo | `powershell.exe -NoProfile -ExecutionPolicy Bypass -File C:\Projetos\orquestrador\pc\modo-jogo.ps1 volta` |

O `jogo` e o `volta` avisam pelo Telegram (comportamento do script). O `volta` pode levar ~7 min.
O painel espera o script por até 15 min (`PAINEL_MODO_JOGO_TIMEOUT`); passado isso, marca
"falha: tempo esgotado", libera as ações e registra o PID no log, sem matar o script.

**Iniciar ou reiniciar a EVI** — um item só; o estado é avaliado nesta ordem:

| # | Estado | Rótulo | O que roda |
|---|---|---|---|
| A | `modo-jogo.json` existe | Iniciar a EVI (sai do modo jogo) | `modo-jogo.ps1 volta` (comando acima) |
| B | sem `modo-jogo.json`, `docker info` falha | Iniciar a EVI (abre o Docker) | `modo-jogo.ps1 volta` |
| C | sem `modo-jogo.json`, Docker ok, `agent-api` não está `running` | Iniciar a EVI | `modo-jogo.ps1 volta` |
| D | sem `modo-jogo.json`, Docker ok, `agent-api` `running` | Reiniciar a EVI | `"C:\Program Files\Docker\Docker\resources\bin\docker.exe" compose restart`, na pasta `C:\Projetos\EVI` |

- "agent-api running" = o `docker ps -a --filter label=com.docker.compose.project=evi` traz o
  container do serviço `agent-api` com estado `running` (o mesmo que
  `docker ps --filter label=com.docker.compose.project=evi --filter label=com.docker.compose.service=agent-api --filter status=running`
  devolver uma linha; o painel usa uma chamada só para listar e decidir).
- O reiniciar não usa `--profile` nem nome de serviço: reinicia os serviços dos perfis ativos, o
  mesmo conjunto que o `volta` sobe. O comando tem até 3 min; passado isso, é encerrado e o
  resultado é "falha: tempo esgotado". Com saída 0, o painel consulta o `/health` a cada 5 s por
  até 3 min: "ok" quando volta `ok`; "voltou com problema: <checks>" se no fim do prazo ainda
  estiver `degraded`/`down`; "falha: EVI não respondeu" se não houver resposta.
- O processo filho não recebe `EVI_API_KEY` nem `EVI_API_URL`; o `docker compose` lê o `.env` da
  pasta por conta própria. O reinício não manda aviso nem faz `POST` à EVI.
- Comandos docker que o painel roda: só `info`, `ps` e `compose restart`. Ele nunca roda
  `compose up`, `compose down`, `compose rm`, `volume rm` nem liga perfis.

## O que o painel lê

**Rotas da EVI** (`http://127.0.0.1:8002`, só loopback, sem proxy, recusa redirecionamento):

- `GET /health` (sem chave);
- `GET /metrics` e `GET /whatsapp/pending` (com `X-Api-Key`);
- `GET /painel/whatsapp/pending` com `X-Painel-Key` (`EVI_PAINEL_KEY`): as pendências com o nome
  do perfil (mostrado como `~Nome`) e o número mascarado; sem essa chave, cai em `/whatsapp/pending`.
- `POST /run-task` só com a lista fechada `list_calendar_events`, `list_tasks` e
  `list_reminders` (qualquer outra ferramenta é recusada antes de sair do painel).

A chave vem de `EVI_API_KEY` em `C:\Projetos\EVI\.env` (lida em memória, só essa variável,
`EVI_API_URL` e `EVI_PAINEL_KEY`) e nunca aparece na página, na dica, no menu, nos logs nem no ambiente do filho.

**Arquivos (lista fechada, só leitura):**

- `C:\Projetos\EVI\logs\notify.jsonl` e `C:\Projetos\EVI\logs\api_tools.jsonl`;
- `C:\Projetos\orquestrador\dias\<AAAA-MM-DD>.md` (hoje no fuso America/Sao_Paulo);
- `C:\Projetos\orquestrador\missoes\*\` → `missao.md`, `spec.md`, `plano.md`, `perguntas.md`,
  `progresso.jsonl`;
- `C:\Projetos\orquestrador\pc\estado\` → `monitor.json`, `modo-jogo.json`, `eventos.csv`
  (JSON com BOM, lidos com `utf-8-sig`);
- `C:\Projetos\orquestrador\melhorias\propostas.md`.

**Nunca lê:** `EVI\logs\evolution_webhook.jsonl`, `EVI\logs\telegram.jsonl`,
`EVI\EVI_WORKSPACE\`, `EVI\data\`, `C:\Projetos\evi-leitor` e, do `EVI\.env`, nada além das duas
variáveis acima. Nenhum texto do WhatsApp: o bloco Hoje usa só os fatos do `/whatsapp/pending`.
Também nunca chama `whatsapp/deliver`, `list_recent_whatsapp_messages`,
`summarize_whatsapp_messages`, `search_whatsapp_conversation`, `get_whatsapp_contact_info` nem
`list_pending_commitments`.

**Ritmo de chamadas** (ícone e janela usam o mesmo cache): `/health` e `/metrics` no máximo a cada
30 s (fora a espera depois de um reiniciar); `docker info` e `docker ps` no máximo a cada 30 s
(fora a reavaliação depois do "Sim"); cada ferramenta do Hoje e `/whatsapp/pending` no máximo a
cada 5 min (fora "Atualizar", do menu ou da página, limitado a uma vez a cada 5 s). As consultas
rodam fora do lock do cache: a página e o ícone nunca esperam uma consulta lenta.

## HTTP

- `Host` diferente de `127.0.0.1:<porta>` ou `localhost:<porta>` → 400.
- `GET /bloco/hoje?atualizar=1` (que chama a EVI) exige o token da página; sem ele, 403.
- `POST /` → 405. Os únicos POST são os de controle (`/acao/<ação>/preparar` e
  `/acao/confirmar`): exigem o token da página (`X-Painel-Token`, gerado a cada processo) e
  `Origin: http://127.0.0.1:<porta>` (senão 403); devolvem 409 com outra ação em andamento.
- Um POST de controle sem a etapa de confirmação (nonce de uso único, vale 2 min) não roda nada.

## Variáveis de ambiente

| Variável | Padrão | Para quê |
|---|---|---|
| `PAINEL_PORTA` | `8090` | porta do servidor |
| `PAINEL_ORQ_DIR` | `C:\Projetos\orquestrador` | pasta do orquestrador |
| `PAINEL_EVI_DIR` | `C:\Projetos\EVI` | pasta da EVI (logs e pasta do `compose restart`) |
| `EVI_ENV_FILE` | `<PAINEL_EVI_DIR>\.env` | de onde ler `EVI_API_URL` e `EVI_API_KEY` |
| `PAINEL_DOCKER` | `C:\Program Files\Docker\Docker\resources\bin\docker.exe` | CLI do docker (um `.py` roda com o Python do painel: usado pelo docker falso dos testes) |
| `PAINEL_MODO_JOGO` | `<PAINEL_ORQ_DIR>\pc\modo-jogo.ps1` | script do modo jogo |
| `PAINEL_LOGS_DIR` | `logs\` desta pasta | logs do painel |
| `PAINEL_HOJE_FERRAMENTAS` | `1` | `0` desliga as consultas do Hoje por `/run-task` (diagnóstico) |
| `PAINEL_RESTART_TIMEOUT`, `PAINEL_SAUDE_ESPERA`, `PAINEL_SAUDE_INTERVALO` | `180`, `180`, `5` | tempos do reiniciar (os testes reduzem) |
| `PAINEL_MODO_JOGO_TIMEOUT` | `900` | quanto o painel espera o `modo-jogo.ps1` |

## Testes

```powershell
.\.venv\Scripts\python -m pytest
```

Tudo roda contra falsos: `tests\falsos\modo-jogo-falso.ps1` (grava os argumentos),
`tests\falsos\docker_falso.py` (grava argumentos, pasta e ambiente; simula `info`, `ps` e
`compose restart` com código de saída e atraso configuráveis) e `tests\falsos\evi_falsa.py`
(servidor HTTP em 127.0.0.1 que conta as chamadas). Nenhum teste toca o script, o docker, a EVI
ou o `.env` reais. O teste do `painel.js` roda o script num Edge headless com perfil temporário,
contra um servidor local de teste (é pulado se o Edge não existir).

## Estrutura

```
painel.pyw           ponto de entrada (pythonw)
painel\app.py        processo: servidor + bandeja + janela, instância única
painel\config.py     variáveis de ambiente
painel\leitores.py   leitores da lista fechada de arquivos
painel\evi.py        cliente da API da EVI (loopback, lista fechada, sem redirecionamento)
painel\docker.py     docker info / ps
painel\monitor.py    cache único, cor, dica e menu
painel\controle.py   modo jogo e iniciar/reiniciar (tabela A–D)
painel\web.py        FastAPI: página, blocos, POST de controle e do tema
painel\marca.py      contorno da EVI (SVG da página e ícone da bandeja)
painel\bandeja.py    ícone (pystray) e caixas Sim/Não nativas
painel\janela.py     janela (pywebview / WebView2)
```
