-- 0003_screening_superseded_by_nullable.sql
--
-- Make screening supersession explicitly old-to-new and nullable:
--   current:    is_current = true,  superseded_by = NULL
--   historical: is_current = false, superseded_by = <replacement id>
--
-- 0001 declared these columns as bigserial, which implies NOT NULL and a
-- nextval default. That made every row require a successor and made a fresh
-- insert self-referential by default. This migration removes both the default
-- and NOT NULL, then enforces the confirmed relationship with CHECK
-- constraints. It does not edit 0001 or 0002, so their recorded checksums
-- remain valid.

-- Data guards: abort before changing anything if existing rows cannot satisfy
-- the target invariant. The guards are intentionally explicit so a bad legacy
-- chain is reconciled deliberately rather than silently repaired.

DO $$
DECLARE
    bad bigint;
BEGIN
    SELECT count(*) INTO bad
    FROM (
        SELECT 1
        FROM screening_l1_results
        GROUP BY opportunity_id, candidate_id, policy_id
        HAVING count(*) FILTER (WHERE is_current) <> 1
    ) scoped;
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_l1_results: % scope(s) do not have exactly one current row; reconcile before applying 0003',
            bad;
    END IF;

    SELECT count(*) INTO bad
    FROM screening_l1_results
    WHERE superseded_by = l1_id
       OR (is_current AND superseded_by IS NOT NULL)
       OR (NOT is_current AND superseded_by IS NULL);
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_l1_results: % row(s) violate old-to-new supersession; reconcile before applying 0003',
            bad;
    END IF;

    SELECT count(*) INTO bad
    FROM screening_l1_results old
    JOIN screening_l1_results replacement
      ON replacement.l1_id = old.superseded_by
    WHERE old.superseded_by IS NOT NULL
      AND (
        old.opportunity_id <> replacement.opportunity_id
        OR old.candidate_id <> replacement.candidate_id
        OR old.policy_id <> replacement.policy_id
      );
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_l1_results: % cross-scope supersession link(s); reconcile before applying 0003',
            bad;
    END IF;

    WITH RECURSIVE walk(start_id, current_id, depth) AS (
        SELECT l1_id, l1_id, 0 FROM screening_l1_results
        UNION ALL
        SELECT w.start_id, r.superseded_by, w.depth + 1
        FROM walk w
        JOIN screening_l1_results r ON r.l1_id = w.current_id
        WHERE r.superseded_by IS NOT NULL
          AND w.depth < 100
    ),
    terminals AS (
        SELECT DISTINCT w.start_id
        FROM walk w
        JOIN screening_l1_results r ON r.l1_id = w.current_id
        WHERE r.is_current
    ),
    unresolved AS (
        SELECT s.l1_id
        FROM screening_l1_results s
        WHERE NOT EXISTS (
            SELECT 1 FROM terminals t WHERE t.start_id = s.l1_id
        )
    )
    SELECT count(*) INTO bad FROM unresolved;
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_l1_results: % row(s) do not reach a current row (cycle or broken chain); reconcile before applying 0003',
            bad;
    END IF;
END;
$$;

DO $$
DECLARE
    bad bigint;
BEGIN
    SELECT count(*) INTO bad
    FROM (
        SELECT 1
        FROM screening_l2_results
        GROUP BY opportunity_id, candidate_id, policy_id
        HAVING count(*) FILTER (WHERE is_current) <> 1
    ) scoped;
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_l2_results: % scope(s) do not have exactly one current row; reconcile before applying 0003',
            bad;
    END IF;

    SELECT count(*) INTO bad
    FROM screening_l2_results
    WHERE superseded_by = l2_id
       OR (is_current AND superseded_by IS NOT NULL)
       OR (NOT is_current AND superseded_by IS NULL);
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_l2_results: % row(s) violate old-to-new supersession; reconcile before applying 0003',
            bad;
    END IF;

    SELECT count(*) INTO bad
    FROM screening_l2_results old
    JOIN screening_l2_results replacement
      ON replacement.l2_id = old.superseded_by
    WHERE old.superseded_by IS NOT NULL
      AND (
        old.opportunity_id <> replacement.opportunity_id
        OR old.candidate_id <> replacement.candidate_id
        OR old.policy_id <> replacement.policy_id
      );
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_l2_results: % cross-scope supersession link(s); reconcile before applying 0003',
            bad;
    END IF;

    WITH RECURSIVE walk(start_id, current_id, depth) AS (
        SELECT l2_id, l2_id, 0 FROM screening_l2_results
        UNION ALL
        SELECT w.start_id, r.superseded_by, w.depth + 1
        FROM walk w
        JOIN screening_l2_results r ON r.l2_id = w.current_id
        WHERE r.superseded_by IS NOT NULL
          AND w.depth < 100
    ),
    terminals AS (
        SELECT DISTINCT w.start_id
        FROM walk w
        JOIN screening_l2_results r ON r.l2_id = w.current_id
        WHERE r.is_current
    ),
    unresolved AS (
        SELECT s.l2_id
        FROM screening_l2_results s
        WHERE NOT EXISTS (
            SELECT 1 FROM terminals t WHERE t.start_id = s.l2_id
        )
    )
    SELECT count(*) INTO bad FROM unresolved;
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_l2_results: % row(s) do not reach a current row (cycle or broken chain); reconcile before applying 0003',
            bad;
    END IF;
END;
$$;

DO $$
DECLARE
    bad bigint;
BEGIN
    SELECT count(*) INTO bad
    FROM (
        SELECT 1
        FROM screening_decisions
        GROUP BY opportunity_id, candidate_id, policy_id
        HAVING count(*) FILTER (WHERE is_current) <> 1
    ) scoped;
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_decisions: % scope(s) do not have exactly one current row; reconcile before applying 0003',
            bad;
    END IF;

    SELECT count(*) INTO bad
    FROM screening_decisions
    WHERE superseded_by = decision_id
       OR (is_current AND superseded_by IS NOT NULL)
       OR (NOT is_current AND superseded_by IS NULL);
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_decisions: % row(s) violate old-to-new supersession; reconcile before applying 0003',
            bad;
    END IF;

    SELECT count(*) INTO bad
    FROM screening_decisions old
    JOIN screening_decisions replacement
      ON replacement.decision_id = old.superseded_by
    WHERE old.superseded_by IS NOT NULL
      AND (
        old.opportunity_id <> replacement.opportunity_id
        OR old.candidate_id <> replacement.candidate_id
        OR old.policy_id <> replacement.policy_id
      );
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_decisions: % cross-scope supersession link(s); reconcile before applying 0003',
            bad;
    END IF;

    WITH RECURSIVE walk(start_id, current_id, depth) AS (
        SELECT decision_id, decision_id, 0 FROM screening_decisions
        UNION ALL
        SELECT w.start_id, r.superseded_by, w.depth + 1
        FROM walk w
        JOIN screening_decisions r ON r.decision_id = w.current_id
        WHERE r.superseded_by IS NOT NULL
          AND w.depth < 100
    ),
    terminals AS (
        SELECT DISTINCT w.start_id
        FROM walk w
        JOIN screening_decisions r ON r.decision_id = w.current_id
        WHERE r.is_current
    ),
    unresolved AS (
        SELECT s.decision_id
        FROM screening_decisions s
        WHERE NOT EXISTS (
            SELECT 1 FROM terminals t WHERE t.start_id = s.decision_id
        )
    )
    SELECT count(*) INTO bad FROM unresolved;
    IF bad > 0 THEN
        RAISE EXCEPTION
            'screening_decisions: % row(s) do not reach a current row (cycle or broken chain); reconcile before applying 0003',
            bad;
    END IF;
END;
$$;

-- Drop the auto-generated default first. If NOT NULL is dropped first, inserts
-- still receive a fresh sequence value and self-reference.
ALTER TABLE screening_l1_results
    ALTER COLUMN superseded_by DROP DEFAULT;
ALTER TABLE screening_l1_results
    ALTER COLUMN superseded_by DROP NOT NULL;

ALTER TABLE screening_l2_results
    ALTER COLUMN superseded_by DROP DEFAULT;
ALTER TABLE screening_l2_results
    ALTER COLUMN superseded_by DROP NOT NULL;

ALTER TABLE screening_decisions
    ALTER COLUMN superseded_by DROP DEFAULT;
ALTER TABLE screening_decisions
    ALTER COLUMN superseded_by DROP NOT NULL;

-- The old sequences are no longer used by these columns.
DROP SEQUENCE IF EXISTS screening_l1_results_superseded_by_seq;
DROP SEQUENCE IF EXISTS screening_l2_results_superseded_by_seq;
DROP SEQUENCE IF EXISTS screening_decisions_superseded_by_seq;

-- Enforce the confirmed invariant: current rows are terminal and historical
-- rows point to a replacement. The self-reference check prevents a row from
-- superseding itself.
ALTER TABLE screening_l1_results
    ADD CONSTRAINT screening_l1_superseded_by_invariant
    CHECK (
        is_current = (superseded_by IS NULL)
        AND (superseded_by IS NULL OR superseded_by <> l1_id)
    );

ALTER TABLE screening_l2_results
    ADD CONSTRAINT screening_l2_superseded_by_invariant
    CHECK (
        is_current = (superseded_by IS NULL)
        AND (superseded_by IS NULL OR superseded_by <> l2_id)
    );

ALTER TABLE screening_decisions
    ADD CONSTRAINT screening_decisions_superseded_by_invariant
    CHECK (
        is_current = (superseded_by IS NULL)
        AND (superseded_by IS NULL OR superseded_by <> decision_id)
    );

-- Replacement note: CHECK constraints are immediate. A safe replacement
-- transaction is:
--   1. insert the replacement with is_current=false and
--      superseded_by=<old id>;
--   2. update the old row to is_current=false and
--      superseded_by=<new id>;
--   3. update the replacement to is_current=true and superseded_by=NULL.
-- This keeps every intermediate state valid and leaves exactly one current row
-- per scope. The application/repository must use this ordering; a plain
-- insert of a new current row while the old row is still current is rejected
-- by the existing partial unique index.
