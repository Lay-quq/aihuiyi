-- PostgreSQL tenant isolation policies.
-- The application sets app.current_organization_id per request before touching tenant tables.

DO $$
DECLARE
  tenant_table text;
  tenant_tables text[] := ARRAY[
    'sessions',
    'agents',
    'evidence_items',
    'rounds',
    'agent_statements',
    'interventions',
    'votes',
    'reports',
    'model_calls',
    'audit_logs',
    'model_connections',
    'model_definitions'
  ];
BEGIN
  FOREACH tenant_table IN ARRAY tenant_tables LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', tenant_table);
    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', tenant_table);
    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', tenant_table);
    EXECUTE format(
      'CREATE POLICY tenant_isolation ON %I USING (organization_id = NULLIF(current_setting(''app.current_organization_id'', true), '''')) WITH CHECK (organization_id = NULLIF(current_setting(''app.current_organization_id'', true), ''''))',
      tenant_table
    );
  END LOOP;
END
$$;
