# Copyright 2026 The Wazo Authors  (see the AUTHORS file)
# SPDX-License-Identifier: GPL-3.0-or-later

from __future__ import annotations

import unittest
from uuid import NAMESPACE_URL, UUID, uuid5

from wazo_chatd.plugin_helpers.tenant import make_uuid5

TENANT_1 = UUID('00000000-0000-4000-8000-000000000201')
TENANT_2 = UUID('00000000-0000-4000-8000-000000000202')


class TestMakeUuid5(unittest.TestCase):
    def test_deterministic(self) -> None:
        result_a = make_uuid5(TENANT_1, '+15551234')
        result_b = make_uuid5(TENANT_1, '+15551234')
        assert result_a == result_b

    def test_different_tenants_produce_different_uuids(self) -> None:
        result_a = make_uuid5(TENANT_1, '+15551234')
        result_b = make_uuid5(TENANT_2, '+15551234')
        assert result_a != result_b

    def test_different_keys_produce_different_uuids(self) -> None:
        result_a = make_uuid5(TENANT_1, '+15551234')
        result_b = make_uuid5(TENANT_1, '+15559876')
        assert result_a != result_b

    def test_same_value_as_the_string_form_of_the_tenant(self) -> None:
        expected = uuid5(NAMESPACE_URL, f'{TENANT_1!s}:+15551234')
        assert make_uuid5(TENANT_1, '+15551234') == expected
