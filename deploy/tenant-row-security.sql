-- Apply with a migration role after ALL application instances use DB._scoped.
-- The application role must be NOSUPERUSER NOBYPASSRLS.
BEGIN;
ALTER TABLE events ENABLE ROW LEVEL SECURITY;
ALTER TABLE events FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS rag_tenant ON events;
CREATE POLICY rag_tenant ON events
    USING (tenant_id = current_setting('rag.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('rag.tenant_id', true));

ALTER TABLE app_data ENABLE ROW LEVEL SECURITY;
ALTER TABLE app_data FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS rag_tenant ON app_data;
CREATE POLICY rag_tenant ON app_data
    USING (tenant_id = current_setting('rag.tenant_id', true))
    WITH CHECK (tenant_id = current_setting('rag.tenant_id', true));
COMMIT;
