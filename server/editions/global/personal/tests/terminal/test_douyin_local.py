# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Device reports cannot grant a phone executor or carry provider credentials."""
import copy
import pytest
from guduu_personal.catalog import native_capabilities as native
from guduu_personal.terminal import douyin_local
from test_native_capabilities import surface


def report():
    value = surface()
    value.update(version=3, actions=list(native.V3_ACTIONS) + ['app.douyin'],
                 permissions={'microphone': 'unknown', 'speech': 'unknown', 'notifications': 'unknown'},
                 douyin_local={'version': 1, 'status': 'disconnected'})
    return value


def test_mac_report_and_prompt():
    value = report()
    assert native.clean(value) == value
    prompt = native.prompt(value)
    assert 'app.douyin' in prompt and 'No phone/cloud executor' in prompt
    assert 'separate' in douyin_local.capability(value, lambda *args: args)[4]


@pytest.mark.parametrize('platform', ['ios', 'ipados'])
def test_phone_cannot_advertise_executor(platform):
    value = report()
    value['platform'] = platform
    with pytest.raises(ValueError):
        native.clean(value)


@pytest.mark.parametrize('mutation', ['secret', 'unpaired', 'version', 'state'])
def test_report_rejects_extra_authority(mutation):
    value = report()
    if mutation == 'secret': value['douyin_local']['access_token'] = 'fixture'
    if mutation == 'unpaired': value['actions'].remove('app.douyin')
    if mutation == 'version': value['douyin_local']['version'] = True
    if mutation == 'state': value['douyin_local']['status'] = 'all_scopes_granted'
    with pytest.raises(ValueError):
        native.clean(value)


def test_discovery_never_invents_a_cloud_connection():
    assert 'unavailable' in douyin_local.capability(None, lambda *args: args)
    assert douyin_local.prompt(None) == ''
    old = surface()
    assert native.clean(copy.deepcopy(old)) == old
