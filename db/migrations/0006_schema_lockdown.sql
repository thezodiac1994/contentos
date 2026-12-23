BEGIN;
-- Function bodies name tables without a schema. Pin each one, so a trigger fired from a session with
-- another search_path (the Supabase dashboard) cannot reach another app's table of the same name.
DO $$ DECLARE f regprocedure; BEGIN
  FOR f IN SELECT p.oid::regprocedure FROM pg_proc p
    WHERE p.pronamespace = current_schema()::regnamespace
      AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e') LOOP
    EXECUTE format('ALTER FUNCTION %s SET search_path = %s', f, current_setting('search_path'));
  END LOOP; END $$;

ALTER TABLE contentos_meta.migrations ENABLE ROW LEVEL SECURITY;

-- In a schema of its own, the Supabase API roles get nothing at all. `public` is left as it was.
DO $$ DECLARE r text; s text := current_schema(); BEGIN
  IF s = 'public' THEN RETURN; END IF;
  EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA %I FROM PUBLIC', s);
  FOR r IN SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated') LOOP
    EXECUTE format('REVOKE ALL ON SCHEMA %I, contentos_meta FROM %I', s, r);
    EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM %I', s, r);
    EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA %I FROM %I', s, r);
  END LOOP; END $$;
COMMIT;
