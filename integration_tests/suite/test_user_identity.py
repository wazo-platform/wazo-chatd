# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import uuid

import pytest
from wazo_chatd_client.exceptions import ChatdError
from wazo_test_helpers.auth import MockUserToken

from .helpers import fixtures
from .helpers.base import (
    TOKEN_SUBTENANT_UUID,
    TOKEN_TENANT_UUID,
    TOKEN_USER_UUID,
    ConnectorIntegrationTest,
    use_asset,
)

USER_UUID = uuid.uuid4()
USER_A_UUID = uuid.uuid4()
USER_B_UUID = uuid.uuid4()
OTHER_TENANT_USER_UUID = uuid.uuid4()
OTHER_TENANT_UUID = uuid.uuid4()


@use_asset('connectors')
class TestUserMeIdentities(ConnectorIntegrationTest):
    def test_list_empty(self):
        result = self.chatd.identities.list_from_user()

        assert result['items'] == []
        assert result['total'] == 0

    def test_list_with_a_malformed_token_uuid_returns_401(self):
        for user_uuid, tenant_uuid in (
            ('not-a-uuid', str(TOKEN_TENANT_UUID)),
            (str(TOKEN_USER_UUID), 'not-a-uuid'),
        ):
            with self.subTest(user_uuid=user_uuid, tenant_uuid=tenant_uuid):
                token = MockUserToken(
                    str(uuid.uuid4()),
                    user_uuid,
                    metadata={'uuid': user_uuid, 'tenant_uuid': tenant_uuid},
                    acl=['chatd.users.me.identities.read'],
                )
                self.auth.set_token(token)
                chatd = self.asset_cls.make_chatd(token=token.token_id)

                with pytest.raises(ChatdError) as exc_info:
                    chatd.identities.list_from_user()

                assert exc_info.value.status_code == 401

    @fixtures.db.user(uuid=TOKEN_USER_UUID, tenant_uuid=TOKEN_TENANT_UUID)
    @fixtures.db.user_identity(
        user_uuid=TOKEN_USER_UUID,
        tenant_uuid=TOKEN_TENANT_UUID,
        backend='test',
        type_='test',
        identity='test:me',
        extra={'provider_resource_id': 'PN-abc123'},
    )
    def test_list_returns_token_user_identities(self, user, identity):
        result = self.chatd.identities.list_from_user()

        assert result['total'] == 1
        assert result['items'][0]['identity'] == 'test:me'
        assert result['items'][0]['backend'] == 'test'
        assert 'extra' not in result['items'][0]

    @fixtures.db.user(uuid=TOKEN_USER_UUID, tenant_uuid=TOKEN_TENANT_UUID)
    @fixtures.db.user_identity(
        user_uuid=TOKEN_USER_UUID,
        tenant_uuid=TOKEN_TENANT_UUID,
        backend='test',
        type_='test',
        identity='test:me',
    )
    @fixtures.db.user(uuid=USER_UUID, tenant_uuid=TOKEN_TENANT_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_UUID,
        tenant_uuid=TOKEN_TENANT_UUID,
        backend='test',
        type_='test',
        identity='test:other',
    )
    def test_list_scoped_to_token_user(
        self,
        user,
        identity,
        other_user,
        other_identity,
    ):
        result = self.chatd.identities.list_from_user()

        assert result['total'] == 1
        assert result['items'][0]['identity'] == 'test:me'

    @fixtures.db.user(uuid=TOKEN_USER_UUID, tenant_uuid=TOKEN_TENANT_UUID)
    @fixtures.db.user_identity(
        user_uuid=TOKEN_USER_UUID,
        tenant_uuid=TOKEN_TENANT_UUID,
        backend='test',
        type_='test',
        identity='test:me',
    )
    @fixtures.db.room(
        users=[
            {'uuid': TOKEN_USER_UUID},
            {'uuid': USER_UUID, 'identity': 'test:external'},
        ],
    )
    def test_list_with_room_uuid_filters_by_reachability(self, user, identity, room):
        result = self.chatd.identities.list_from_user(room_uuid=str(room.uuid))

        assert result['total'] == 1
        assert result['items'][0]['identity'] == 'test:me'

    @fixtures.db.user(uuid=TOKEN_USER_UUID, tenant_uuid=TOKEN_TENANT_UUID)
    @fixtures.db.user_identity(
        user_uuid=TOKEN_USER_UUID,
        tenant_uuid=TOKEN_TENANT_UUID,
        backend='test',
        type_='test',
        identity='test:me',
    )
    def test_list_with_unknown_room_uuid_returns_404(self, user, identity):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.list_from_user(room_uuid=str(uuid.uuid4()))

        assert exc_info.value.status_code == 404

    def test_list_with_invalid_room_uuid_returns_400(self):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.list_from_user(room_uuid='not-a-uuid')

        assert exc_info.value.status_code == 400

    @fixtures.db.user(uuid=TOKEN_USER_UUID, tenant_uuid=TOKEN_TENANT_UUID)
    @fixtures.db.user(uuid=USER_UUID, tenant_uuid=TOKEN_TENANT_UUID)
    @fixtures.db.user_identity(
        user_uuid=TOKEN_USER_UUID,
        tenant_uuid=TOKEN_TENANT_UUID,
        backend='test',
        type_='test',
        identity='test:me',
    )
    @fixtures.db.user_identity(
        user_uuid=USER_UUID,
        tenant_uuid=TOKEN_TENANT_UUID,
        backend='test',
        type_='test',
        identity='test:recipient',
    )
    @fixtures.db.room(
        users=[
            {'uuid': TOKEN_USER_UUID},
            {'uuid': USER_UUID},
        ],
    )
    def test_list_with_room_uuid_wazo_user_recipient(
        self, me, recipient, my_identity, recipient_identity, room
    ):
        result = self.chatd.identities.list_from_user(room_uuid=str(room.uuid))

        assert result['total'] == 1
        assert result['items'][0]['identity'] == 'test:me'
        returned_identities = [item['identity'] for item in result['items']]
        assert 'test:recipient' not in returned_identities

    @fixtures.db.user(uuid=TOKEN_USER_UUID, tenant_uuid=TOKEN_TENANT_UUID)
    @fixtures.db.user(uuid=USER_UUID, tenant_uuid=TOKEN_TENANT_UUID)
    @fixtures.db.room(
        users=[
            {'uuid': TOKEN_USER_UUID},
            {'uuid': USER_UUID},
        ],
    )
    def test_list_with_room_uuid_internal_only_returns_empty(self, me, recipient, room):
        result = self.chatd.identities.list_from_user(room_uuid=str(room.uuid))

        assert result['total'] == 0
        assert result['items'] == []


@use_asset('connectors')
class TestIdentityList(ConnectorIntegrationTest):
    def test_list_empty(self):
        result = self.chatd.identities.list()

        assert result['items'] == []
        assert result['total'] == 0

    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID,
        backend='test',
        type_='test',
        identity='test:a',
    )
    @fixtures.db.user(uuid=USER_B_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_B_UUID,
        backend='test',
        type_='test',
        identity='test:b',
    )
    def test_list_returns_all_identities_in_tenant(
        self, user_a, identity_a, user_b, identity_b
    ):
        result = self.chatd.identities.list()

        assert result['total'] == 2
        identities = sorted(result['items'], key=lambda i: i['identity'])
        assert identities[0]['identity'] == 'test:a'
        assert identities[1]['identity'] == 'test:b'

    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID,
        backend='test',
        type_='test',
        identity='test:owner',
    )
    def test_list_response_includes_owner_fields(self, user, identity):
        result = self.chatd.identities.list()

        assert result['total'] == 1
        item = result['items'][0]
        assert item['user_uuid'] == str(USER_A_UUID)
        assert item['tenant_uuid'] == str(TOKEN_TENANT_UUID)

    @fixtures.db.user(uuid=USER_A_UUID, tenant_uuid=TOKEN_TENANT_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID,
        tenant_uuid=TOKEN_TENANT_UUID,
        backend='test',
        type_='test',
        identity='test:tenant-a',
    )
    @fixtures.db.user(uuid=OTHER_TENANT_USER_UUID, tenant_uuid=TOKEN_SUBTENANT_UUID)
    @fixtures.db.user_identity(
        user_uuid=OTHER_TENANT_USER_UUID,
        tenant_uuid=TOKEN_SUBTENANT_UUID,
        backend='test',
        type_='test',
        identity='test:tenant-b',
    )
    def test_list_token_sees_only_its_own_tenant(
        self,
        tenant_a_user,
        tenant_a_identity,
        tenant_b_user,
        tenant_b_identity,
    ):
        chatd = self.make_user_chatd(OTHER_TENANT_USER_UUID, TOKEN_SUBTENANT_UUID)

        result = chatd.identities.list(tenant_uuid=str(TOKEN_SUBTENANT_UUID))

        assert result['total'] == 1
        assert result['items'][0]['identity'] == 'test:tenant-b'


@use_asset('connectors')
class TestIdentityListPagination(ConnectorIntegrationTest):
    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(user_uuid=USER_A_UUID, identity='test:a')
    @fixtures.db.user_identity(user_uuid=USER_A_UUID, identity='test:b')
    @fixtures.db.user_identity(user_uuid=USER_A_UUID, identity='test:c')
    def test_limit_caps_items_and_separates_total_from_filtered(self, user, a, b, c):
        result = self.chatd.identities.list(limit=2)

        assert [i['identity'] for i in result['items']] == ['test:a', 'test:b']
        assert result['filtered'] == 3
        assert result['total'] == 3

    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(user_uuid=USER_A_UUID, backend='test', identity='test:1')
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID, backend='other', identity='other:1'
    )
    def test_filter_reflects_in_filtered_but_not_total(self, user, t, o):
        result = self.chatd.identities.list(backend='test')

        assert [i['identity'] for i in result['items']] == ['test:1']
        assert result['filtered'] == 1
        assert result['total'] == 2

    def test_invalid_order_returns_400(self):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.list(order='not_a_column')

        assert exc_info.value.status_code == 400

    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user(uuid=USER_B_UUID)
    @fixtures.db.user_identity(user_uuid=USER_A_UUID, identity='test:a')
    @fixtures.db.user_identity(user_uuid=USER_B_UUID, identity='test:b')
    def test_user_uuid_filter_accepts_comma_separated(self, user_a, user_b, a, b):
        result = self.chatd.identities.list(user_uuid=f'{USER_A_UUID},{USER_B_UUID}')

        identities = sorted(i['identity'] for i in result['items'])
        assert identities == ['test:a', 'test:b']
        assert result['filtered'] == 2

    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(user_uuid=USER_A_UUID, backend='test', identity='test:1')
    def test_type_filter_uses_documented_query_name(self, user, identity):
        match = self.chatd.identities.list(type='test')
        miss = self.chatd.identities.list(type='other')

        assert match['filtered'] == 1
        assert miss['filtered'] == 0


@use_asset('connectors')
class TestIdentityItem(ConnectorIntegrationTest):
    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID,
        backend='test',
        type_='test',
        identity='test:item',
    )
    def test_get(self, user, identity):
        result = self.chatd.identities.get(str(identity.uuid))

        assert result['uuid'] == str(identity.uuid)
        assert result['identity'] == 'test:item'
        assert result['user_uuid'] == str(USER_A_UUID)
        assert result['tenant_uuid'] == str(TOKEN_TENANT_UUID)

    def test_get_unknown_returns_404(self):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.get(str(uuid.uuid4()))

        assert exc_info.value.status_code == 404


@use_asset('connectors')
class TestIdentityCreate(ConnectorIntegrationTest):
    @fixtures.db.user(uuid=USER_A_UUID)
    def test_create(self, user):
        result = self.chatd.identities.create(
            {
                'user_uuid': str(USER_A_UUID),
                'backend': 'test',
                'type': 'test',
                'identity': 'test:create',
            }
        )

        assert result['user_uuid'] == str(USER_A_UUID)
        assert result['tenant_uuid'] == str(TOKEN_TENANT_UUID)
        assert result['backend'] == 'test'
        assert result['type'] == 'test'
        assert result['identity'] == 'test:create'
        uuid.UUID(result['uuid'])

    @fixtures.db.user(uuid=USER_A_UUID)
    def test_create_oversized_identity_returns_400(self, user):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.create(
                {
                    'user_uuid': str(USER_A_UUID),
                    'backend': 'test',
                    'type': 'test',
                    'identity': 'x' * 257,
                }
            )

        assert exc_info.value.status_code == 400

    @fixtures.db.user(uuid=USER_A_UUID)
    def test_create_oversized_extra_returns_400(self, user):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.create(
                {
                    'user_uuid': str(USER_A_UUID),
                    'backend': 'test',
                    'type': 'test',
                    'identity': 'test:oversize-extra',
                    'extra': {'blob': 'x' * 5000},
                }
            )

        assert exc_info.value.status_code == 400

    def test_create_unknown_user_returns_404(self):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.create(
                {
                    'user_uuid': str(uuid.uuid4()),
                    'backend': 'test',
                    'type': 'test',
                    'identity': 'test:nouser',
                }
            )

        assert exc_info.value.status_code == 404

    def test_create_for_user_in_other_tenant_returns_404(self):
        target_user_uuid = uuid.uuid4()
        self.auth.set_users(
            {
                'uuid': str(target_user_uuid),
                'tenant_uuid': str(OTHER_TENANT_UUID),
            }
        )

        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.create(
                {
                    'user_uuid': str(target_user_uuid),
                    'backend': 'test',
                    'type': 'test',
                    'identity': 'test:cross-tenant-create',
                }
            )

        assert exc_info.value.status_code == 404
        assert exc_info.value.error_id == 'unknown-user'

    def test_create_for_user_with_a_malformed_tenant_returns_404(self):
        target_user_uuid = uuid.uuid4()
        self.auth.set_users(
            {'uuid': str(target_user_uuid), 'tenant_uuid': 'not-a-uuid'}
        )

        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.create(
                {
                    'user_uuid': str(target_user_uuid),
                    'backend': 'test',
                    'type': 'test',
                    'identity': 'test:malformed-tenant',
                }
            )

        assert exc_info.value.status_code == 404
        assert exc_info.value.error_id == 'unknown-user'
        assert self.chatd.identities.list()['total'] == 0

    @fixtures.db.user(uuid=USER_A_UUID)
    def test_create_unknown_backend_returns_400(self, user):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.create(
                {
                    'user_uuid': str(USER_A_UUID),
                    'backend': 'nonexistent-backend',
                    'type': 'test',
                    'identity': 'test:badbackend',
                }
            )

        assert exc_info.value.status_code == 400
        assert exc_info.value.error_id == 'unknown-backend'

    @fixtures.db.user(uuid=USER_A_UUID)
    def test_create_with_extra_persists_and_round_trips(self, user):
        extra = {'provider_resource_id': 'PN-abc', 'priority': 1}

        created = self.chatd.identities.create(
            {
                'user_uuid': str(USER_A_UUID),
                'backend': 'test',
                'type': 'test',
                'identity': 'test:extra-roundtrip',
                'extra': extra,
            }
        )

        assert created['extra'] == extra

        fetched = self.chatd.identities.get(created['uuid'])
        assert fetched['extra'] == extra

        listed = self.chatd.identities.list(user_uuid=str(USER_A_UUID))
        match = next(i for i in listed['items'] if i['uuid'] == created['uuid'])
        assert match['extra'] == extra

    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID,
        backend='test',
        type_='test',
        identity='test:dup',
    )
    def test_create_duplicate_identity_returns_409(self, user, identity):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.create(
                {
                    'user_uuid': str(USER_A_UUID),
                    'backend': 'test',
                    'type': 'test',
                    'identity': 'test:dup',
                }
            )

        assert exc_info.value.status_code == 409
        assert exc_info.value.error_id == 'duplicate-identity'


@use_asset('connectors')
class TestIdentityUpdate(ConnectorIntegrationTest):
    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID,
        backend='test',
        type_='test',
        identity='test:original',
    )
    def test_update_identity_value(self, user, identity):
        self.chatd.identities.update(
            str(identity.uuid),
            {'identity': 'test:updated'},
        )

        persisted = self.chatd.identities.get(str(identity.uuid))
        assert persisted['identity'] == 'test:updated'

    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID,
        backend='test',
        type_='test',
        identity='test:put-shape',
    )
    def test_update_response_body_returns_full_identity(self, user, identity):
        response = self.chatd.identities.update(
            str(identity.uuid),
            {'identity': 'test:put-shape-updated', 'extra': {'k': 'v'}},
        )

        assert set(response.keys()) == {
            'uuid',
            'tenant_uuid',
            'user_uuid',
            'backend',
            'type',
            'identity',
            'extra',
        }
        assert response['uuid'] == str(identity.uuid)
        assert response['identity'] == 'test:put-shape-updated'
        assert response['extra'] == {'k': 'v'}

    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user(uuid=USER_B_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID,
        backend='test',
        type_='test',
        identity='test:reassign',
    )
    def test_update_rejects_user_uuid_with_400(self, user_a, user_b, identity):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.update(
                str(identity.uuid),
                {'user_uuid': str(USER_B_UUID)},
            )

        assert exc_info.value.status_code == 400

        persisted = self.chatd.identities.get(str(identity.uuid))
        assert persisted['user_uuid'] == str(USER_A_UUID)

    def test_update_unknown_identity_returns_404(self):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.update(
                str(uuid.uuid4()),
                {'identity': 'test:foo'},
            )

        assert exc_info.value.status_code == 404

    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID,
        backend='test',
        type_='test',
        identity='test:immutable',
    )
    def test_update_silently_drops_backend_and_type(self, user, identity):
        self.chatd.identities.update(
            str(identity.uuid),
            {
                'identity': 'test:still-updates',
                'backend': 'other-backend',
                'type': 'other-type',
            },
        )

        persisted = self.chatd.identities.get(str(identity.uuid))
        assert persisted['identity'] == 'test:still-updates'
        assert persisted['backend'] == 'test'
        assert persisted['type'] == 'test'


@use_asset('connectors')
class TestIdentityDelete(ConnectorIntegrationTest):
    @fixtures.db.user(uuid=USER_A_UUID)
    @fixtures.db.user_identity(
        user_uuid=USER_A_UUID,
        backend='test',
        type_='test',
        identity='test:delete',
    )
    def test_delete(self, user, identity):
        identity_uuid = str(identity.uuid)

        self.chatd.identities.delete(identity_uuid)

        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.get(identity_uuid)
        assert exc_info.value.status_code == 404

    def test_delete_unknown_returns_404(self):
        with pytest.raises(ChatdError) as exc_info:
            self.chatd.identities.delete(str(uuid.uuid4()))

        assert exc_info.value.status_code == 404


@use_asset('connectors')
class TestIdentityAuth(ConnectorIntegrationTest):
    def test_missing_or_invalid_token_returns_401(self):
        for bad_token in ['', str(uuid.uuid4())]:
            chatd = self.asset_cls.make_chatd(token=bad_token)

            with pytest.raises(ChatdError) as exc_info:
                chatd.identities.list()

            assert exc_info.value.status_code == 401
