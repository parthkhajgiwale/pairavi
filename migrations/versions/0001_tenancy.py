"""tenancy: tenant, app_user, entitlement, usage_event, audit_event with row-level security

Revision ID: 0001
Revises:
"""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TENANT_TABLES = ["app_user", "entitlement", "usage_event", "audit_event"]


def upgrade() -> None:
    # --- helper functions read by every policy -------------------------------------------
    # Unset or empty variable -> NULL -> comparison is never true -> no rows (fail closed).
    op.execute("""
        CREATE FUNCTION app_current_tenant() RETURNS uuid LANGUAGE sql STABLE AS $$
          SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid
        $$
    """)
    op.execute("""
        CREATE FUNCTION app_is_platform() RETURNS boolean LANGUAGE sql STABLE AS $$
          SELECT COALESCE(current_setting('app.platform', true), '') = 'on'
        $$
    """)

    # --- tenant ----------------------------------------------------------------------------
    op.execute("""
        CREATE TABLE tenant (
          id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          name        text NOT NULL,
          state       text NOT NULL,
          district    text NOT NULL,
          created_at  timestamptz NOT NULL DEFAULT now()
        )
    """)

    # --- app_user (FR-ADM-01, roles per BRD section 4) -------------------------------------
    op.execute("""
        CREATE TABLE app_user (
          id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id        uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
          email            text NOT NULL,
          full_name        text NOT NULL,
          role             text NOT NULL CHECK (role IN
                             ('chamber_admin','advocate','clerk','typist','client')),
          external_subject text,
          is_active        boolean NOT NULL DEFAULT true,
          created_at       timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE UNIQUE INDEX app_user_email_uq ON app_user (tenant_id, lower(email))")
    op.execute("""
        CREATE UNIQUE INDEX app_user_subject_uq ON app_user (tenant_id, external_subject)
        WHERE external_subject IS NOT NULL
    """)

    # --- entitlement (FR-PLT-01, FR-PLT-02) ------------------------------------------------
    op.execute("""
        CREATE TABLE entitlement (
          tenant_id           uuid PRIMARY KEY REFERENCES tenant(id) ON DELETE CASCADE,
          status              text NOT NULL DEFAULT 'trial' CHECK (status IN
                                ('trial','active','grace','suspended','closed')),
          plan                text NOT NULL DEFAULT 'trial',
          max_users           integer NOT NULL DEFAULT 5,
          max_dictation_hours integer NOT NULL DEFAULT 10,
          max_storage_gb      integer NOT NULL DEFAULT 5,
          languages           text[] NOT NULL DEFAULT '{hi,en}',
          features            jsonb NOT NULL DEFAULT '{}',
          grace_ends_at       timestamptz,
          updated_at          timestamptz NOT NULL DEFAULT now()
        )
    """)

    # --- usage_event (FR-PLT-03) -----------------------------------------------------------
    op.execute("""
        CREATE TABLE usage_event (
          id          bigserial PRIMARY KEY,
          tenant_id   uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
          kind        text NOT NULL CHECK (kind IN
                        ('dictation_seconds','gpu_seconds','ocr_pages','llm_tokens',
                         'storage_bytes','messages_sent')),
          quantity    numeric(18,3) NOT NULL CHECK (quantity >= 0),
          ref         text,
          occurred_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX usage_event_idx ON usage_event (tenant_id, kind, occurred_at)")

    # --- audit_event (FR-ADM-05, NFR-11): ids and metadata only, never client content -------
    op.execute("""
        CREATE TABLE audit_event (
          id            bigserial PRIMARY KEY,
          tenant_id     uuid NOT NULL REFERENCES tenant(id) ON DELETE RESTRICT,
          actor_user_id uuid,
          actor_label   text,
          action        text NOT NULL,
          entity        text,
          entity_id     text,
          request_id    text,
          detail        jsonb NOT NULL DEFAULT '{}',
          occurred_at   timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX audit_event_idx ON audit_event (tenant_id, occurred_at)")
    # Immutable from the application's point of view.
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON audit_event FROM pairavi_app")

    # --- row-level security ---------------------------------------------------------------
    # FORCE makes the policies apply even to the table owner.
    for t in ["tenant", *TENANT_TABLES]:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")

    # tenant: a chamber sees only its own row; only the platform creates/changes/deletes tenants.
    op.execute("""
        CREATE POLICY tenant_select ON tenant FOR SELECT
          USING (id = app_current_tenant() OR app_is_platform())
    """)
    op.execute("CREATE POLICY tenant_insert ON tenant FOR INSERT WITH CHECK (app_is_platform())")
    op.execute("""
        CREATE POLICY tenant_update ON tenant FOR UPDATE
          USING (app_is_platform()) WITH CHECK (app_is_platform())
    """)
    op.execute("CREATE POLICY tenant_delete ON tenant FOR DELETE USING (app_is_platform())")

    # tenant-owned tables: rows visible and writable only for the current tenant.
    for t in TENANT_TABLES:
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {t} FOR ALL
              USING (tenant_id = app_current_tenant())
              WITH CHECK (tenant_id = app_current_tenant())
        """)
    # Platform operations (onboarding, entitlement, metering); audit stays tenant-only.
    for t in ["app_user", "entitlement", "usage_event"]:
        op.execute(f"""
            CREATE POLICY platform_all ON {t} FOR ALL
              USING (app_is_platform()) WITH CHECK (app_is_platform())
        """)


def downgrade() -> None:
    for t in ["audit_event", "usage_event", "entitlement", "app_user", "tenant"]:
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
    op.execute("DROP FUNCTION IF EXISTS app_is_platform()")
    op.execute("DROP FUNCTION IF EXISTS app_current_tenant()")
