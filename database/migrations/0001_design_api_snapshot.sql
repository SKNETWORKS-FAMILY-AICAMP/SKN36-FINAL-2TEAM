-- #200 Add API fields that cannot be reconstructed from normalized calculation columns.
-- Existing results remain unchanged. Review before applying to a shared environment.
ALTER TABLE design.design_results ADD COLUMN api_snapshot jsonb;
ALTER TABLE design.design_revisions ADD COLUMN budget_overrun_confirmed boolean;
