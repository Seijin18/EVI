# Changes na fila

Changes **já propostos por completo** (proposal, design, tasks, specs delta) que
aguardam a vez. O projeto mantém um único change ativo em `openspec/changes/`;
o que está aqui não aparece em `openspec list` e não é implementado.

Para ativar o próximo, depois de arquivar o atual:

```bash
openspec list                      # deve estar vazio
git mv openspec/queued/<slug> openspec/changes/<slug>
openspec validate <slug> --strict
```

Antes de ativar, releia o `design.md`: o código pode ter mudado desde a proposta
(em especial, paths citados em `Files:`).

Ordem (06/11, por relevância e consumo de LLM; dependências respeitadas): [`BACKLOG.md`](../BACKLOG.md) → "Fila atual" (#62–#68; `evi-study-manage` é o #79, inserido antes do #68).

| Change | Por que está aqui |
|---|---|
| `evi-whatsapp-isolation` | #81, pedido do usuário em 2026-12-01: executar **antes** de `evi-capability-gaps`; 0 LLM novo |
| `evi-capability-gaps` | Depois de `evi-study-calendar`; ~0 LLM |
| `evi-study-manage` | #79, depois de `evi-capability-gaps` e **antes** de `evi-approval-inbox` (que migra as confirmações `s1:`); 0 LLM |
| `evi-approval-inbox` | Depois de `evi-study-manage`: migra as confirmações criadas pelos anteriores (`p1:`, `s1:`, lacunas) |
