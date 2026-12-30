"""Add the coordinator account role and class/section assignments."""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_context().dialect.name == "postgresql":
        op.execute("ALTER TYPE userrole ADD VALUE IF NOT EXISTS 'COORDINATOR'")
    op.create_table(
        "coordinator_assignments",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("coordinator_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("class_id", sa.Integer(), sa.ForeignKey("classes.id", ondelete="CASCADE"), nullable=False),
        sa.Column("section_id", sa.Integer(), sa.ForeignKey("sections.id", ondelete="CASCADE")),
        sa.UniqueConstraint("coordinator_id", "class_id", "section_id", name="uq_coordinator_section"),
    )
    op.create_index("uq_coordinator_whole_class", "coordinator_assignments", ["coordinator_id", "class_id"], unique=True,
                    postgresql_where=sa.text("section_id IS NULL"), sqlite_where=sa.text("section_id IS NULL"))


def downgrade():
    if op.get_context().as_sql:
        raise RuntimeError("Coordinator downgrade requires an online check for coordinator accounts")
    if op.get_bind().execute(sa.text("SELECT 1 FROM users WHERE CAST(role AS VARCHAR) = 'COORDINATOR' LIMIT 1")).first():
        raise RuntimeError("Coordinator accounts must be resolved before downgrading 0004")
    # PostgreSQL may retain the unused enum label; no previous-version account uses it.
    op.drop_table("coordinator_assignments")
