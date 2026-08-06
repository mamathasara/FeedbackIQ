"""add ml prediction source and confidence

Revision ID: b7fab45d8a19
Revises: 823c07b3f7b1
Create Date: 2026-08-05 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = 'b7fab45d8a19'
down_revision: Union[str, None] = '823c07b3f7b1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # server_default backfills every existing row to "GPT" — accurate history,
    # since the ML classifier didn't exist before this migration.
    op.add_column(
        'ai_predictions',
        sa.Column('prediction_source', sa.String(length=10), nullable=False, server_default='GPT'),
    )
    op.add_column(
        'ai_predictions',
        sa.Column('ml_confidence', sa.Float(), nullable=True),
    )
    op.create_check_constraint(
        'ck_ai_predictions_prediction_source',
        'ai_predictions',
        "prediction_source IN ('ML', 'GPT')",
    )


def downgrade() -> None:
    op.drop_constraint('ck_ai_predictions_prediction_source', 'ai_predictions', type_='check')
    op.drop_column('ai_predictions', 'ml_confidence')
    op.drop_column('ai_predictions', 'prediction_source')
