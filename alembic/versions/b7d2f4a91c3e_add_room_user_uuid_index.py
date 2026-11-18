# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

"""add room user uuid index

Revision ID: b7d2f4a91c3e
Revises: 4ca51d8f3bb2

"""

from alembic import op

# revision identifiers, used by Alembic.
revision = 'b7d2f4a91c3e'
down_revision = '4ca51d8f3bb2'


def upgrade() -> None:
    op.create_index(
        'chatd_room_user__idx__uuid',
        'chatd_room_user',
        ['uuid'],
    )


def downgrade() -> None:
    op.drop_index('chatd_room_user__idx__uuid', table_name='chatd_room_user')
