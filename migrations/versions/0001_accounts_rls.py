"""Create accounts and private user-owned records."""
from alembic import op
import sqlalchemy as sa

revision = "0001_accounts_rls"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    op.create_table("users",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
    for table in ("saved_places", "saved_routes", "search_history"):
        if table == "saved_places":
            op.create_table(table, sa.Column("id", sa.Integer(), primary_key=True), sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("label", sa.String(240), nullable=False), sa.Column("latitude", sa.Float(), nullable=False), sa.Column("longitude", sa.Float(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False), sa.CheckConstraint("latitude >= -90 AND latitude <= 90"), sa.CheckConstraint("longitude >= -180 AND longitude <= 180"))
        elif table == "saved_routes":
            op.create_table(table, sa.Column("id", sa.Integer(), primary_key=True), sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("start_label", sa.String(240), nullable=False), sa.Column("end_label", sa.String(240), nullable=False), sa.Column("distance_m", sa.Integer(), nullable=False), sa.Column("route_geojson", sa.Text(), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
        else:
            op.create_table(table, sa.Column("id", sa.Integer(), primary_key=True), sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False), sa.Column("query_text", sa.String(240), nullable=False), sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False))
        op.create_index(f"ix_{table}_user_id", table, ["user_id"])
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY {table}_owner_policy ON {table} USING (user_id = nullif(current_setting('app.current_user_id', true), '')::integer) WITH CHECK (user_id = nullif(current_setting('app.current_user_id', true), '')::integer)")

def downgrade():
    for table in ("search_history", "saved_routes", "saved_places", "users"):
        op.drop_table(table)
