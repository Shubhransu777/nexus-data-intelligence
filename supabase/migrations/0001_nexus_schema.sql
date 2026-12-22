-- Nexus Data Intelligence Engine — Phase 1 + Phase 2 Postgres Schema with Strict RLS
-- Applied to Supabase project: iikqyqkbrknisvmgfwvp (nexus-data-intelligence)

-- Note: See apply_migration 'nexus_phase1_phase2_schema' for the authoritative DDL.
-- Every table enforces Row-Level Security (RLS) scoped to (select auth.uid()) = owner_id.
-- No anon grants are issued; unauthenticated visitors browse the isolated Golden Pack demo.
