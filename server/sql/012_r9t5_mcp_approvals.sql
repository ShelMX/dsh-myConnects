-- 012: MCP-слой и честный гейт согласований (R9T5).
--
-- 1. `origin` расширяется до `mcp` и `tool`: DSH-агент присылает
--    `x-conn-origin: tool`, любой другой MCP-клиент — `mcp`. Без этого
--    заявка не создаётся и необратимая операция падает на CHECK ещё до
--    согласования (воспроизведено на v0.11.1).
-- 2. `consumed_at` — отметка одноразовости. Заявка подтверждается человеком,
--    а расходуется только исполнением; `NULL` значит «ещё не исполнялась».
--
-- Миграция только расширяет схему: старый код её не замечает, откат —
-- предыдущий тег без удаления данных.
begin;

alter table conn.approvals add column if not exists consumed_at timestamp with time zone;

alter table conn.approvals drop constraint if exists approvals_origin_check;

alter table conn.approvals
  add constraint approvals_origin_check
  check (origin = any (array['chat'::text, 'telegram'::text, 'max'::text, 'cli'::text, 'mcp'::text, 'tool'::text]));

commit;
