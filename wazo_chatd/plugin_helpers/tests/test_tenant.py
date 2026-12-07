# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from hamcrest import assert_that, calling, contains_exactly, equal_to, raises
from xivo.auth_verifier import Unauthorized

from wazo_chatd.plugin_helpers.tenant import get_tenant_uuids, get_token_uuids

USER_UUID = '00000000-0000-4000-8000-000000000301'
TENANT_UUID = '00000000-0000-4000-8000-000000000201'
SUBTENANT_UUID = '00000000-0000-4000-8000-000000000202'
MALFORMED_UUIDS = (
    'not-a-uuid',
    '',
    'None',
    '00000000-0000-4000-8000-00000000030',
    '00000000-0000-4000-8000-000000000301-extra',
    42,
    ['00000000-0000-4000-8000-000000000301'],
)


def _token(user_uuid: object, tenant_uuid: object) -> Mock:
    return Mock(uuid='token-id', user_uuid=user_uuid, tenant_uuid=tenant_uuid)


class TestGetTokenUuids(unittest.TestCase):
    def test_returns_the_user_and_tenant_of_the_token_as_uuid(self) -> None:
        with patch(
            'wazo_chatd.plugin_helpers.tenant.token', _token(USER_UUID, TENANT_UUID)
        ):
            user_uuid, tenant_uuid = get_token_uuids()

        assert type(user_uuid) is UUID
        assert type(tenant_uuid) is UUID
        assert_that(user_uuid, equal_to(UUID(USER_UUID)))
        assert_that(tenant_uuid, equal_to(UUID(TENANT_UUID)))

    def test_raises_unauthorized_without_a_user_uuid(self) -> None:
        with patch('wazo_chatd.plugin_helpers.tenant.token', _token(None, TENANT_UUID)):
            assert_that(calling(get_token_uuids), raises(Unauthorized))

    def test_raises_unauthorized_without_a_tenant_uuid(self) -> None:
        with patch('wazo_chatd.plugin_helpers.tenant.token', _token(USER_UUID, None)):
            assert_that(calling(get_token_uuids), raises(Unauthorized))

    def test_raises_unauthorized_on_a_malformed_user_uuid(self) -> None:
        for malformed in MALFORMED_UUIDS:
            with (
                self.subTest(user_uuid=malformed),
                patch(
                    'wazo_chatd.plugin_helpers.tenant.token',
                    _token(malformed, TENANT_UUID),
                ),
                self.assertLogs('wazo_chatd', level='DEBUG') as logs,
            ):
                assert_that(calling(get_token_uuids), raises(Unauthorized))

                assert logs.output == [
                    'WARNING:wazo_chatd.plugin_helpers.uuids:'
                    f'Dropping a token: {malformed!r} is not a uuid'
                ]

    def test_raises_unauthorized_on_a_malformed_tenant_uuid(self) -> None:
        for malformed in MALFORMED_UUIDS:
            with (
                self.subTest(tenant_uuid=malformed),
                patch(
                    'wazo_chatd.plugin_helpers.tenant.token',
                    _token(USER_UUID, malformed),
                ),
                self.assertLogs('wazo_chatd', level='DEBUG') as logs,
            ):
                assert_that(calling(get_token_uuids), raises(Unauthorized))

                assert logs.output == [
                    'WARNING:wazo_chatd.plugin_helpers.uuids:'
                    f'Dropping a token: {malformed!r} is not a uuid'
                ]


class TestGetTenantUuids(unittest.TestCase):
    def test_returns_the_detected_tenant_as_uuid(self) -> None:
        tenant = Mock(uuid=TENANT_UUID)
        with patch('wazo_chatd.plugin_helpers.tenant.Tenant') as tenant_cls:
            tenant_cls.autodetect.return_value = tenant
            result = get_tenant_uuids()

        assert_that(result, contains_exactly(UUID(TENANT_UUID)))
        assert all(type(uuid) is UUID for uuid in result)

    def test_recurse_returns_the_visible_tenants_as_uuid(self) -> None:
        tenant = Mock(uuid=TENANT_UUID)
        visible = [Mock(uuid=TENANT_UUID), Mock(uuid=SUBTENANT_UUID)]
        token = Mock()
        token.visible_tenants.return_value = visible
        with (
            patch('wazo_chatd.plugin_helpers.tenant.Tenant') as tenant_cls,
            patch('wazo_chatd.plugin_helpers.tenant.token', token),
        ):
            tenant_cls.autodetect.return_value = tenant
            result = get_tenant_uuids(recurse=True)

        token.visible_tenants.assert_called_once_with(TENANT_UUID)
        assert_that(result, contains_exactly(UUID(TENANT_UUID), UUID(SUBTENANT_UUID)))
        assert all(type(uuid) is UUID for uuid in result)
