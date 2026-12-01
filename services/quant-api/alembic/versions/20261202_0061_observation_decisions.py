"""Append user decisions to an original observation without creating execution events."""
from alembic import op

revision = "20261202_0061"
down_revision = "20261128_0060"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE trade_journal_observation_decisions (
            id uuid PRIMARY KEY,
            observation_id uuid NOT NULL REFERENCES trade_journal_observations(id),
            trading_day date NOT NULL,
            kind text NOT NULL CHECK (kind IN ('PARTICIPATE','WAIT','PASS','COMMENT')),
            retrospective boolean NOT NULL,
            occurred_at timestamptz NOT NULL,
            recorded_at timestamptz NOT NULL,
            plans jsonb NOT NULL CHECK (jsonb_typeof(plans) = 'array'),
            reason text NOT NULL CHECK (length(trim(reason)) BETWEEN 1 AND 8000),
            CHECK (occurred_at <= recorded_at AND (retrospective OR occurred_at = recorded_at))
        )
    """)
    op.execute("CREATE INDEX journal_decision_timeline ON trade_journal_observation_decisions(observation_id,occurred_at,recorded_at,id)")
    op.execute("CREATE INDEX journal_decision_day ON trade_journal_observation_decisions(trading_day,observation_id)")


def downgrade():
    op.execute("""
        DO $$ BEGIN
            LOCK TABLE trade_journal_observation_decisions IN ACCESS EXCLUSIVE MODE;
            IF EXISTS (SELECT 1 FROM trade_journal_observation_decisions) THEN
                RAISE EXCEPTION 'TRADE_JOURNAL_DECISIONS_NOT_EMPTY';
            END IF;
        END $$
    """)
    op.drop_table("trade_journal_observation_decisions")
