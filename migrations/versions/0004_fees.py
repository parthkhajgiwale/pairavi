"""fees: agreed fee per case and fee instalments (FR-FEE-01..05)

Revision ID: 0004
Revises: 0003

Payments are a financial record, so the application role may not edit or hard-delete them:
it can add a payment and mark it deleted (who and when), nothing else. The database enforces
this, not just the application code.
"""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE case_fee (
          tenant_id    uuid NOT NULL,
          case_id      uuid NOT NULL,
          agreed_total numeric(14,2) CHECK (agreed_total >= 0),
          updated_at   timestamptz NOT NULL DEFAULT now(),
          PRIMARY KEY (tenant_id, case_id),
          FOREIGN KEY (tenant_id, case_id) REFERENCES court_case (tenant_id, id)
            ON DELETE CASCADE
        )
    """)

    op.execute("""
        CREATE TABLE fee_payment (
          id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
          tenant_id      uuid NOT NULL,
          case_id        uuid NOT NULL,
          paid_on        date NOT NULL,
          amount         numeric(14,2) NOT NULL CHECK (amount > 0),
          mode           text NOT NULL CHECK (mode IN ('cash','upi','cheque','bank_transfer')),
          reference      text,
          received_by_id uuid,
          note           text,
          created_by     uuid,
          created_at     timestamptz NOT NULL DEFAULT now(),
          deleted_at     timestamptz,
          deleted_by     uuid,
          FOREIGN KEY (tenant_id, case_id) REFERENCES court_case (tenant_id, id)
            ON DELETE CASCADE,
          FOREIGN KEY (tenant_id, received_by_id) REFERENCES app_user (tenant_id, id)
            ON DELETE SET NULL (received_by_id),
          FOREIGN KEY (tenant_id, created_by) REFERENCES app_user (tenant_id, id)
            ON DELETE SET NULL (created_by),
          FOREIGN KEY (tenant_id, deleted_by) REFERENCES app_user (tenant_id, id)
            ON DELETE SET NULL (deleted_by)
        )
    """)
    op.execute("""
        CREATE INDEX fee_payment_case_idx ON fee_payment (tenant_id, case_id, paid_on DESC)
        WHERE deleted_at IS NULL
    """)
    op.execute("""
        CREATE INDEX fee_payment_date_idx ON fee_payment (tenant_id, paid_on)
        WHERE deleted_at IS NULL
    """)

    # A payment can be added and marked deleted, never edited or removed.
    op.execute("REVOKE UPDATE, DELETE, TRUNCATE ON fee_payment FROM pairavi_app")
    op.execute("GRANT UPDATE (deleted_at, deleted_by) ON fee_payment TO pairavi_app")

    for t in ("case_fee", "fee_payment"):
        op.execute(f"ALTER TABLE {t} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {t} FORCE ROW LEVEL SECURITY")
        op.execute(f"""
            CREATE POLICY tenant_isolation ON {t} FOR ALL
              USING (tenant_id = app_current_tenant())
              WITH CHECK (tenant_id = app_current_tenant())
        """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS fee_payment CASCADE")
    op.execute("DROP TABLE IF EXISTS case_fee CASCADE")
