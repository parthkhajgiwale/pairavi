"""hearings: hearing history per case, and the purpose of the next hearing

Revision ID: 0003
Revises: 0002
"""

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # What the next hearing is for (shown in the daily diary).
    op.execute("ALTER TABLE court_case ADD COLUMN next_purpose text")

    # --- hearing history (FR-CAS-06): date, purpose, what happened, order, next date, who ----
    op.execute("""
        CREATE TABLE hearing (
          id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id      uuid NOT NULL,
          case_id        uuid NOT NULL,
          hearing_date   date NOT NULL,
          purpose        text,
          proceedings    text,
          order_summary  text,
          next_date      date,
          next_purpose   text,
          attended_by_id uuid,
          created_by     uuid,
          created_at     timestamptz NOT NULL DEFAULT now(),
          updated_at     timestamptz NOT NULL DEFAULT now(),
          CONSTRAINT hearing_next_not_before CHECK (next_date IS NULL OR next_date >= hearing_date),
          FOREIGN KEY (tenant_id, case_id) REFERENCES court_case (tenant_id, id)
            ON DELETE CASCADE,
          FOREIGN KEY (tenant_id, attended_by_id) REFERENCES app_user (tenant_id, id)
            ON DELETE SET NULL (attended_by_id),
          FOREIGN KEY (tenant_id, created_by) REFERENCES app_user (tenant_id, id)
            ON DELETE SET NULL (created_by)
        )
    """)
    op.execute("""
        CREATE INDEX hearing_case_idx ON hearing (tenant_id, case_id, hearing_date DESC)
    """)

    op.execute("ALTER TABLE hearing ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE hearing FORCE ROW LEVEL SECURITY")
    op.execute("""
        CREATE POLICY tenant_isolation ON hearing FOR ALL
          USING (tenant_id = app_current_tenant())
          WITH CHECK (tenant_id = app_current_tenant())
    """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS hearing CASCADE")
    op.execute("ALTER TABLE court_case DROP COLUMN IF EXISTS next_purpose")
