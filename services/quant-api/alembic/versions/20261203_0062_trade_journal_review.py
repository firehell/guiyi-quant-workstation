"""Persist monthly reviews and user-authored library entries."""
from alembic import op

revision = "20261203_0062"
down_revision = "20261202_0061"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        ALTER TABLE trade_journal_summaries
            DROP CONSTRAINT trade_journal_summaries_period_check,
            ADD CONSTRAINT trade_journal_summaries_period_check CHECK (period IN ('day','week','month')),
            ADD CONSTRAINT journal_month_anchor CHECK (period <> 'month' OR extract(day FROM anchor)=1)
    """)
    # The original unnamed anchor constraint permits only days and Mondays.
    op.execute("""
        ALTER TABLE trade_journal_summaries
            DROP CONSTRAINT trade_journal_summaries_check,
            ADD CONSTRAINT journal_week_anchor CHECK (period <> 'week' OR extract(isodow FROM anchor)=1)
    """)
    op.execute("ALTER TABLE trade_journal_cases ADD COLUMN strategy text")
    op.execute("""
        CREATE TABLE trade_journal_library (
            id uuid PRIMARY KEY,
            version integer NOT NULL CHECK (version >= 1),
            content jsonb NOT NULL,
            case_id uuid REFERENCES trade_journal_cases(id),
            observation_id uuid REFERENCES trade_journal_observations(id),
            updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
            CHECK ((case_id IS NULL) <> (observation_id IS NULL))
        )
    """)
    op.execute("""
        CREATE TABLE trade_journal_tag_preferences (
            tag text PRIMARY KEY,
            label text NOT NULL,
            disabled boolean NOT NULL
        )
    """)


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM trade_journal_summaries WHERE period='month')
                OR EXISTS (SELECT 1 FROM trade_journal_library)
                OR EXISTS (SELECT 1 FROM trade_journal_tag_preferences)
                OR EXISTS (SELECT 1 FROM trade_journal_cases WHERE strategy IS NOT NULL) THEN
                RAISE EXCEPTION 'Journal review records require this migration';
            END IF;
        END $$
    """)
    op.execute("DROP TABLE trade_journal_tag_preferences, trade_journal_library")
    op.execute("ALTER TABLE trade_journal_cases DROP COLUMN strategy")
    op.execute("""
        ALTER TABLE trade_journal_summaries
            DROP CONSTRAINT journal_week_anchor,
            DROP CONSTRAINT journal_month_anchor,
            DROP CONSTRAINT trade_journal_summaries_period_check,
            ADD CONSTRAINT trade_journal_summaries_period_check CHECK (period IN ('day','week')),
            ADD CONSTRAINT trade_journal_summaries_check CHECK (period='day' OR extract(isodow FROM anchor)=1)
    """)
