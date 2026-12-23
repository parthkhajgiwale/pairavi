"""cases: tenant_profile, case_counter, court_case, case_party (with row-level security)

Revision ID: 0002
Revises: 0001

Cross-tenant references are blocked in the database itself: foreign keys that point at another
tenant-owned table include tenant_id, so a row can never reference a different chamber's row,
even if application code has a bug (foreign-key checks bypass row-level security).
"""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

MATTER_TYPES = (
    "'civil','criminal','revenue','family','consumer','mact','labour','execution',"
    "'appeal','revision'"
)
OUTCOMES = "'allowed','dismissed','compromised','withdrawn','decreed','acquitted','convicted'"


def upgrade() -> None:
    # Composite-key targets for tenant-safe foreign keys.
    op.execute("ALTER TABLE app_user ADD CONSTRAINT app_user_tenant_id_uq UNIQUE (tenant_id, id)")

    # --- office profile (FR-ONB-02/03, FR-ADM-02) -------------------------------------------
    op.execute("""
        CREATE TABLE tenant_profile (
          tenant_id           uuid PRIMARY KEY REFERENCES tenant(id) ON DELETE CASCADE,
          office_code         text CHECK (office_code ~ '^[A-Z0-9]{2,10}$'),
          letterhead_left     text[] NOT NULL DEFAULT '{}',
          letterhead_right    text[] NOT NULL DEFAULT '{}',
          clerks_can_see_fees boolean NOT NULL DEFAULT false,
          updated_at          timestamptz NOT NULL DEFAULT now()
        )
    """)

    # --- running number per office and year (FR-CAS-03): never reused ----------------------
    op.execute("""
        CREATE TABLE case_counter (
          tenant_id uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
          year      integer NOT NULL,
          last      integer NOT NULL DEFAULT 0,
          PRIMARY KEY (tenant_id, year)
        )
    """)

    # --- case register (FR-CAS-01, 02, 09) -------------------------------------------------
    op.execute(f"""
        CREATE TABLE court_case (
          id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id            uuid NOT NULL REFERENCES tenant(id) ON DELETE CASCADE,
          file_no              text,
          court                text NOT NULL,
          bench                text,
          case_type            text NOT NULL,
          case_no              text,
          case_year            integer CHECK (case_year BETWEEN 1900 AND 2200),
          cnr                  text CHECK (cnr ~ '^[A-Z0-9]{{16}}$'),
          filing_date          date,
          matter_type          text NOT NULL CHECK (matter_type IN ({MATTER_TYPES})),
          law_regime           text CHECK (law_regime IN ('ipc_crpc','bns_bnss')),
          fir_no               text,
          police_station       text,
          our_side             smallint CHECK (our_side IN (1,2)),
          acts_sections        text[] NOT NULL DEFAULT '{{}}',
          stage                text,
          next_date            date,
          handling_advocate_id uuid,
          status               text NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
          outcome              text CHECK (outcome IN ({OUTCOMES})),
          closed_on            date,
          created_by           uuid,
          created_at           timestamptz NOT NULL DEFAULT now(),
          updated_at           timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT court_case_tenant_id_uq UNIQUE (tenant_id, id),
          CONSTRAINT court_case_closed_has_outcome
            CHECK ((status = 'closed') = (outcome IS NOT NULL)),
          CONSTRAINT court_case_advocate_fk FOREIGN KEY (tenant_id, handling_advocate_id)
            REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (handling_advocate_id),
          CONSTRAINT court_case_creator_fk FOREIGN KEY (tenant_id, created_by)
            REFERENCES app_user (tenant_id, id) ON DELETE SET NULL (created_by)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX court_case_file_no_uq ON court_case (tenant_id, file_no)
        WHERE file_no IS NOT NULL
    """)
    op.execute("""
        CREATE UNIQUE INDEX court_case_cnr_uq ON court_case (tenant_id, cnr)
        WHERE cnr IS NOT NULL
    """)
    op.execute("""
        CREATE INDEX court_case_next_date_idx ON court_case (tenant_id, next_date)
        WHERE status = 'open'
    """)
    op.execute("CREATE INDEX court_case_updated_idx ON court_case (tenant_id, updated_at DESC)")

    # --- parties: several per side, with role labels (FR-CAS-01) ---------------------------
    op.execute("""
        CREATE TABLE case_party (
          id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id  uuid NOT NULL,
          case_id    uuid NOT NULL,
          side       smallint NOT NULL CHECK (side IN (1,2)),
          position   integer NOT NULL DEFAULT 0,
          name       text NOT NULL,
          role_label text,
          FOREIGN KEY (tenant_id, case_id) REFERENCES court_case (tenant_id, id) ON DELETE CASCADE
        )
    """)
    op.execute("CREATE INDEX case_party_case_idx ON case_party (tenant_id, case_id)")

    # --- row-level security ---------------------------------------------------------------
    for t in ["tenant_profile", "case_counter", "court_case", "case_party"]:
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {t} FOR ALL
              USING (tenant_id = app_current_tenant())
              WITH CHECK (tenant_id = app_current_tenant())
        """)
    # Tanat support may correct an office profile (e.g. change an office code). It never sees cases.
    op.execute("""
        CREATE POLICY platform_all ON tenant_profile FOR ALL
          USING (app_is_platform()) WITH CHECK (app_is_platform())
    """)


def downgrade() -> None:
    for t in ["case_party", "court_case", "case_counter", "tenant_profile"]:
        op.execute(f"DROP TABLE IF EXISTS {t} CASCADE")
    op.execute("ALTER TABLE app_user DROP CONSTRAINT IF EXISTS app_user_tenant_id_uq")
