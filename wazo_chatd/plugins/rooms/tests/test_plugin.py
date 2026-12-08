# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from wazo_chatd.plugins.rooms.plugin import Plugin

WAZO_UUID = UUID('00000000-0000-4000-8000-000000001000')


class TestPluginLoad(unittest.TestCase):
    def test_the_service_holds_the_config_uuid_as_uuid(self) -> None:
        dependencies = {
            'api': Mock(),
            'config': {'uuid': str(WAZO_UUID)},
            'dao': Mock(),
            'bus_publisher': Mock(),
            'hooks': Mock(),
        }

        with patch('wazo_chatd.plugins.rooms.plugin.RoomService') as service:
            Plugin().load(dependencies)

        wazo_uuid = service.call_args.args[0]
        assert wazo_uuid == WAZO_UUID
        assert type(wazo_uuid) is UUID
