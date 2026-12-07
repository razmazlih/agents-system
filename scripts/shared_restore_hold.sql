-- Applied in the same transaction as a signed archive's offline restore. The
-- original database and archive preserve the original values. Earlier schema
-- versions can lack some tables and do not require any automatic migration.
SET LOCAL search_path TO pg_catalog, relay_cluster;
DO $$
BEGIN
    IF to_regclass('relay_cluster.workers') IS NOT NULL THEN
        UPDATE relay_cluster.workers SET active=false,last_seen=NULL,credential_hash='restore_hold';
    END IF;
    IF to_regclass('relay_cluster.cluster_members') IS NOT NULL THEN
        UPDATE relay_cluster.cluster_members SET revoked_at=now() WHERE revoked_at IS NULL;
        UPDATE relay_cluster.cluster_invitations SET revoked_at=now() WHERE revoked_at IS NULL;
    END IF;
    IF to_regclass('relay_cluster.control_users') IS NOT NULL THEN
        UPDATE relay_cluster.control_users SET credential_hash=NULL WHERE credential_hash IS NOT NULL;
    END IF;
    IF to_regclass('relay_cluster.personal_learning_controllers') IS NOT NULL THEN
        UPDATE relay_cluster.personal_learning_controllers SET running=false WHERE running;
    END IF;
    IF to_regclass('relay_cluster.learning_policies') IS NOT NULL THEN
        UPDATE relay_cluster.learning_policies SET enabled=false,generation=generation+1 WHERE enabled;
    END IF;
    IF to_regclass('relay_cluster.learning_runtime_policies') IS NOT NULL THEN
        UPDATE relay_cluster.learning_runtime_policies SET state='restore_hold' WHERE state IN ('pending','active');
    END IF;
    IF to_regclass('relay_cluster.tasks') IS NOT NULL THEN
        UPDATE relay_cluster.tasks SET status='failed',lease_hash=NULL,lease_until=NULL,
            error='restore_uncertain',updated_at=now() WHERE status IN ('queued','leased');
    END IF;
    IF to_regclass('relay_cluster.audit') IS NOT NULL THEN
        INSERT INTO relay_cluster.audit(action) VALUES ('database_restored');
    END IF;
END;
$$;
