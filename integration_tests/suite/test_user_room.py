# Copyright 2019-2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

import uuid

from hamcrest import (
    assert_that,
    calling,
    contains_inanyorder,
    empty,
    equal_to,
    has_entries,
    has_properties,
    none,
    not_,
)
from wazo_chatd_client.exceptions import ChatdError
from wazo_test_helpers.hamcrest.raises import raises
from wazo_test_helpers.hamcrest.uuid_ import uuid_

from wazo_chatd.database.models import Room

from .helpers import fixtures
from .helpers.base import (
    TOKEN_TENANT_UUID,
    TOKEN_USER_UUID,
    WAZO_UUID,
    APIIntegrationTest,
    use_asset,
)

UUID = str(uuid.uuid4())
UUID_2 = str(uuid.uuid4())

USER_1 = {'uuid': str(uuid.uuid4())}
USER_2 = {'uuid': str(uuid.uuid4())}
USER_3 = {'uuid': str(uuid.uuid4())}


@use_asset('base')
class TestUserRoom(APIIntegrationTest):
    @fixtures.http.room()
    @fixtures.http.room()
    @fixtures.db.room()
    def test_list(self, room_1, room_2, _):
        rooms = self.chatd.rooms.list_from_user()
        assert_that(
            rooms,
            has_entries(
                items=contains_inanyorder(
                    has_entries(
                        uuid=room_1['uuid'],
                        users=contains_inanyorder(
                            *[has_entries(**u) for u in room_1['users']]
                        ),
                    ),
                    has_entries(
                        uuid=room_2['uuid'],
                        users=contains_inanyorder(
                            *[has_entries(**u) for u in room_2['users']]
                        ),
                    ),
                ),
                total=equal_to(2),
                filtered=equal_to(2),
            ),
        )

    @fixtures.http.room(users=[USER_1])
    @fixtures.http.room(users=[USER_2])
    @fixtures.http.room(users=[USER_1, USER_2])
    def test_list_by_user_uuid(self, room_1, room_2, room_3):
        user_uuids = [USER_1['uuid']]
        rooms = self.chatd.rooms.list_from_user(user_uuids=user_uuids)
        assert_that(
            rooms,
            has_entries(
                items=contains_inanyorder(
                    has_entries(uuid=room_1['uuid']),
                    has_entries(uuid=room_3['uuid']),
                ),
                total=equal_to(2),
                filtered=equal_to(2),
            ),
        )

        user_uuids = [str(TOKEN_USER_UUID), USER_1['uuid']]
        rooms = self.chatd.rooms.list_from_user(user_uuids=user_uuids)
        assert_that(
            rooms,
            has_entries(
                items=contains_inanyorder(
                    has_entries(uuid=room_1['uuid']),
                    has_entries(uuid=room_3['uuid']),
                ),
                total=equal_to(2),
                filtered=equal_to(2),
            ),
        )

        user_uuids = [str(TOKEN_USER_UUID), USER_1['uuid'], USER_2['uuid']]
        rooms = self.chatd.rooms.list_from_user(user_uuids=user_uuids)
        assert_that(
            rooms,
            has_entries(
                items=contains_inanyorder(
                    has_entries(uuid=room_3['uuid']),
                ),
                total=equal_to(1),
                filtered=equal_to(1),
            ),
        )

        user_uuids = [str(TOKEN_USER_UUID), USER_1['uuid'], USER_3['uuid']]
        rooms = self.chatd.rooms.list_from_user(user_uuids=user_uuids)
        assert_that(
            rooms,
            has_entries(
                items=empty(),
                total=equal_to(0),
                filtered=equal_to(0),
            ),
        )

    @fixtures.http.room(users=[USER_1])
    @fixtures.http.room(users=[USER_2])
    @fixtures.http.room(users=[USER_1, USER_2])
    @fixtures.db.room(users=[{'uuid': USER_1['uuid']}, {'uuid': USER_2['uuid']}])
    def test_list_ignores_rooms_of_other_users(self, room_1, room_2, room_3, _):
        rooms = self.chatd.rooms.list_from_user()
        assert_that(
            rooms,
            has_entries(
                items=contains_inanyorder(
                    has_entries(uuid=room_1['uuid']),
                    has_entries(uuid=room_2['uuid']),
                    has_entries(uuid=room_3['uuid']),
                ),
                total=equal_to(3),
                filtered=equal_to(3),
            ),
        )

        rooms = self.chatd.rooms.list_from_user(user_uuids=[USER_1['uuid']])
        assert_that(
            rooms,
            has_entries(
                items=contains_inanyorder(
                    has_entries(uuid=room_1['uuid']),
                    has_entries(uuid=room_3['uuid']),
                ),
                total=equal_to(2),
                filtered=equal_to(2),
            ),
        )

    @fixtures.db.room(users=[{'uuid': USER_1['uuid']}, {'uuid': USER_2['uuid']}])
    def test_list_when_user_has_no_room(self, _):
        rooms = self.chatd.rooms.list_from_user()
        assert_that(
            rooms,
            has_entries(
                items=empty(),
                total=equal_to(0),
                filtered=equal_to(0),
            ),
        )

    @fixtures.db.room(users=[{'uuid': USER_1['uuid']}, {'uuid': USER_2['uuid']}])
    def test_list_by_user_uuid_when_no_room_is_shared(self, _):
        rooms = self.chatd.rooms.list_from_user(user_uuids=[USER_1['uuid']])
        assert_that(
            rooms,
            has_entries(
                items=empty(),
                total=equal_to(0),
                filtered=equal_to(0),
            ),
        )

    @fixtures.http.room(users=[USER_1])
    @fixtures.db.room(users=[{'uuid': USER_1['uuid']}, {'uuid': USER_2['uuid']}])
    def test_list_by_own_user_uuid(self, room, _):
        rooms = self.chatd.rooms.list_from_user(user_uuids=[str(TOKEN_USER_UUID)])
        assert_that(
            rooms,
            has_entries(
                items=contains_inanyorder(has_entries(uuid=room['uuid'])),
                total=equal_to(1),
                filtered=equal_to(1),
            ),
        )

    def test_create(self):
        room_args = {
            'name': 'test-room',
            'users': [
                {
                    'uuid': str(TOKEN_USER_UUID),
                    'tenant_uuid': str(TOKEN_TENANT_UUID),
                    'wazo_uuid': str(WAZO_UUID),
                },
                {'uuid': UUID, 'tenant_uuid': UUID, 'wazo_uuid': UUID},
            ],
        }
        headers = {'name': 'chatd_user_room_created'}
        event_accumulator = self.bus.accumulator(headers=headers)

        room = self.chatd.rooms.create_from_user(room_args)

        assert_that(
            room,
            has_entries(
                uuid=uuid_(),
                name=room_args['name'],
                users=contains_inanyorder(
                    *[has_entries(**u) for u in room_args['users']]
                ),
            ),
        )

        event = event_accumulator.accumulate(with_headers=True)
        assert_that(
            event,
            contains_inanyorder(
                has_entries(
                    message=has_entries(
                        data=has_entries(name=room_args['name']),
                        required_acl=f'events.chatd.users.{TOKEN_USER_UUID}.rooms.created',
                    ),
                    headers=has_entries(tenant_uuid=str(TOKEN_TENANT_UUID)),
                ),
                has_entries(
                    message=has_entries(
                        data=has_entries(name=room_args['name']),
                        required_acl=f'events.chatd.users.{UUID}.rooms.created',
                    ),
                    headers=has_entries(tenant_uuid=str(TOKEN_TENANT_UUID)),
                ),
            ),
        )
        self._delete_room(room)

    def test_create_with_many_users(self):
        room_args = {
            'name': 'test-group-room',
            'users': [
                {
                    'uuid': str(TOKEN_USER_UUID),
                    'tenant_uuid': str(TOKEN_TENANT_UUID),
                    'wazo_uuid': str(WAZO_UUID),
                },
                {'uuid': UUID, 'tenant_uuid': UUID, 'wazo_uuid': UUID},
                {'uuid': UUID_2, 'tenant_uuid': UUID_2, 'wazo_uuid': UUID_2},
            ],
        }
        headers = {'name': 'chatd_user_room_created'}
        event_accumulator = self.bus.accumulator(headers=headers)

        room = self.chatd.rooms.create_from_user(room_args)

        assert_that(
            room,
            has_entries(
                uuid=uuid_(),
                name=room_args['name'],
                users=contains_inanyorder(
                    *[has_entries(**u) for u in room_args['users']]
                ),
            ),
        )

        event = event_accumulator.accumulate(with_headers=True)
        expected_entries = [
            has_entries(
                message=has_entries(
                    data=has_entries(name=room_args['name']),
                    required_acl=f'events.chatd.users.{uuid}.rooms.created',
                ),
                headers=has_entries(tenant_uuid=str(TOKEN_TENANT_UUID)),
            )
            for uuid in (TOKEN_USER_UUID, UUID, UUID_2)
        ]
        assert_that(event, contains_inanyorder(*expected_entries))

        self._delete_room(room)

    def test_create_minimal_parameters(self):
        room_args = {'users': [{'uuid': UUID}]}

        room = self.chatd.rooms.create_from_user(room_args)

        assert_that(
            room,
            has_entries(
                uuid=uuid_(),
                name=none(),
                users=contains_inanyorder(
                    has_entries(
                        uuid=str(TOKEN_USER_UUID),
                        tenant_uuid=str(TOKEN_TENANT_UUID),
                        wazo_uuid=str(WAZO_UUID),
                    ),
                    has_entries(
                        uuid=room_args['users'][0]['uuid'],
                        tenant_uuid=str(TOKEN_TENANT_UUID),
                        wazo_uuid=str(WAZO_UUID),
                    ),
                ),
            ),
        )
        self._delete_room(room)

    @fixtures.http.room(users=[USER_1, USER_2, USER_3])
    def test_create_when_a_group_of_users_already_exists(self, existing_room):
        room_args = {
            'users': [USER_1, USER_2],
        }
        room = self.chatd.rooms.create_from_user(room_args)

        assert_that(room['uuid'], not_(existing_room['uuid']))
        self._delete_room(room)

    @fixtures.http.room(users=[USER_1, USER_2])
    def test_create_when_a_subset_of_users_already_exists(self, existing_room):
        room_args = {
            'users': [USER_1, USER_2, USER_3],
        }
        room = self.chatd.rooms.create_from_user(room_args)

        assert_that(room['uuid'], not_(existing_room['uuid']))
        self._delete_room(room)

    def _delete_room(self, room):
        self._session.query(Room).filter(Room.uuid == room['uuid']).delete()
        self._session.commit()

    @fixtures.http.room(name='old')
    def test_create_when_already_exists(self, existing_room):
        room_args = {
            'name': 'ignored',
            'users': existing_room['users'],
        }
        room = self.chatd.rooms.create_from_user(room_args)

        assert_that(
            room,
            has_entries(
                uuid=existing_room['uuid'],
                name=existing_room['name'],
                users=existing_room['users'],
            ),
        )

    def test_create_with_wrong_users_number(self):
        # 100 + current user = 101
        room_args = {
            'users': [
                {
                    'uuid': str(TOKEN_USER_UUID),
                    'tenant_uuid': str(TOKEN_TENANT_UUID),
                    'wazo_uuid': str(WAZO_UUID),
                },
            ]
            + self._generate_users(100)
        }
        self._assert_create_raise_400_users_error(room_args)

        # 100 without current user = 101
        room_args = {'users': self._generate_users(100)}
        self._assert_create_raise_400_users_error(room_args)

        room_args = {'users': []}
        self._assert_create_raise_400_users_error(room_args)

        room_args = {}
        self._assert_create_raise_400_users_error(room_args)

    def _generate_users(self, number):
        return [
            {
                'uuid': str(uuid.uuid4()),
                'tenant_uuid': str(uuid.uuid4()),
                'wazo_uuid': str(uuid.uuid4()),
            }
            for _ in range(number)
        ]

    def _assert_create_raise_400_users_error(self, room):
        assert_that(
            calling(self.chatd.rooms.create_from_user).with_args(room),
            raises(
                ChatdError,
                has_properties(
                    status_code=400,
                    details=has_entries(
                        users=has_entries(
                            constraint_id='length', constraint={'min': 2, 'max': 100}
                        )
                    ),
                ),
            ),
        )

    def test_create_with_same_user(self):
        room_args = {
            'users': [
                {
                    'uuid': str(TOKEN_USER_UUID),
                    'tenant_uuid': str(TOKEN_TENANT_UUID),
                    'wazo_uuid': str(WAZO_UUID),
                },
                {
                    'uuid': str(TOKEN_USER_UUID),
                    'tenant_uuid': str(TOKEN_TENANT_UUID),
                    'wazo_uuid': str(WAZO_UUID),
                },
            ]
        }
        assert_that(
            calling(self.chatd.rooms.create_from_user).with_args(room_args),
            raises(ChatdError, has_properties(status_code=400)),
        )

    def test_that_empty_body_for_post_rooms_returns_400(self):
        self.assert_empty_body_returns_400([('post', 'users/me/rooms')])
