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

Ordem (06/11, por relevância e consumo de LLM; dependências respeitadas): [`BACKLOG.md`](../BACKLOG.md) → "Fila atual" (#62–#68).

| Change | Por que está aqui |
|---|---|
| `evi-contact-identity` | 06/11, da falha da busca "Lígia": identidade validada do contato (telefone E.164 único, pessoa × grupo, busca em SQL); depois de `evi-contact-policy` (ambos tocam `whatsapp_contacts`/`db.py`); 0 LLM |
| `evi-conversation-search` | 06/11, da pergunta "tem algo sobre o Marcelo na conversa com a Lígia?" (29/10): busca de termo dentro da conversa de um contato, só na timeline local; depois de `evi-contact-identity` (precisa de `contact_policy` do ativo); 0 LLM |
| `evi-backup-restore` | F13 (segurança, médio); independente dos demais, 0 LLM — pode ser ativado agora (`evi-contact-policy` arquivado em 07/11) |
| `evi-answer-validation` | 27/10, do artigo KDMiLe 2025: verificador de resposta (sombra), rigor das avaliações, juiz amostral; independente, ~20 chamadas de LLM/semana — pode entrar logo após `evi-contact-policy` |
| `evi-study-calendar` | Fila de 20/10 (`evi-contact-policy` arquivado em 07/11); 0 LLM |
| `evi-capability-gaps` | Depois de `evi-study-calendar`; ~0 LLM |
| `evi-approval-inbox` | Depois de `evi-capability-gaps`: migra as confirmações criadas pelos três anteriores |
