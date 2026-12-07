# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import UUID

from wazo_chatd.plugins.teams_presence.services import TeamsService

USER_UUID = UUID('00000000-0000-4000-8000-000000000301')
OTHER_USER_UUID = UUID('00000000-0000-4000-8000-000000000302')
TENANT_UUID = UUID('00000000-0000-4000-8000-000000000201')
CONFIG = {'teams_presence': {'microsoft_graph_url': 'https://graph'}}


def _synchronizer(user_uuid: UUID, teams_user_id: str) -> Mock:
    return Mock(
        user_uuid=str(user_uuid),
        tenant_uuid=str(TENANT_UUID),
        teams_user_id=teams_user_id,
    )


class TestTeamsService(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.aio = Mock()
        self.aio.schedule_coroutine.side_effect = lambda coroutine: coroutine.close()
        self.presence_service = Mock()
        self.service = TeamsService(
            self.aio, Mock(), Mock(), CONFIG, Mock(), Mock(), self.presence_service
        )

    def test_is_connected_matches_a_uuid(self) -> None:
        self.service._synchronizers[USER_UUID] = _synchronizer(USER_UUID, 'teams-1')

        assert self.service.is_connected(USER_UUID)
        assert not self.service.is_connected(OTHER_USER_UUID)

    def test_user_uuid_from_teams_returns_the_uuid_key(self) -> None:
        self.service._synchronizers[USER_UUID] = _synchronizer(USER_UUID, 'teams-1')

        result = self.service.user_uuid_from_teams('teams-1')

        assert result == USER_UUID
        assert type(result) is UUID
        assert self.service.user_uuid_from_teams('teams-2') is None

    def test_update_presence_reads_the_user_with_uuid_values(self) -> None:
        self.service._synchronizers[USER_UUID] = _synchronizer(USER_UUID, 'teams-1')

        self.service.update_presence('unavailable', USER_UUID)

        self.presence_service.get.assert_called_once_with([TENANT_UUID], USER_UUID)
        tenant_uuids, user_uuid = self.presence_service.get.call_args.args
        assert type(tenant_uuids[0]) is UUID
        assert type(user_uuid) is UUID

    async def test_create_subscription_keys_on_the_uuid(self) -> None:
        user_config = {'user_uuid': str(USER_UUID), 'tenant_uuid': str(TENANT_UUID)}
        with (
            patch.object(
                self.service,
                '_fetch_configuration',
                AsyncMock(return_value=user_config),
            ),
            patch(
                'wazo_chatd.plugins.teams_presence.services.SubscriptionRenewer'
            ) as renewer,
        ):
            await self.service.create_subscription(USER_UUID)

        assert list(self.service._synchronizers) == [USER_UUID]
        renewer.return_value.start.assert_called_once_with()

    async def test_initialize_parses_the_connected_users_of_wazo_auth(self) -> None:
        self.aio.execute = AsyncMock(return_value={'items': [{'uuid': str(USER_UUID)}]})
        with patch.object(self.service, 'create_subscription', AsyncMock()) as create:
            await self.service._initialize()

        create.assert_called_once_with(USER_UUID)
        assert type(create.call_args.args[0]) is UUID
