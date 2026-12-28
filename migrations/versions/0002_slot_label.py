"""Format times without colon-prefixed numeric bind markers."""

from alembic import op

revision = "0002"
down_revision = "0001"


def upgrade():
    op.drop_constraint("schedule_slots_check", "schedule_slots", type_="check")
    op.create_check_constraint(
        "slot_label",
        "schedule_slots",
        "label=to_char(starts,'HH24:MI') || '-' || to_char(ends,'HH24:MI')",
    )


def downgrade():
    op.drop_constraint("slot_label", "schedule_slots", type_="check")
    op.create_check_constraint(
        "schedule_slots_check",
        "schedule_slots",
        "label=lpad(id::text,2,'0') || 'NULL-' || (id+2)::text || 'NULL'",
    )
