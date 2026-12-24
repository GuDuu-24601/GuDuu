# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from types import SimpleNamespace
import pytest
from guduu_node_org.channel_ai_models import ChannelTaskSettings, ChannelModels
from guduu_node_org.service import OrgError
from test_workspace_ai_settings import ai, save
from test_workspace import linked


def scoped(ai, **kwargs):
    settings, linked = ai
    settings.platform_factory = SimpleNamespace(dialogue_enabled=True)
    settings.model_factory = SimpleNamespace(supports=lambda _: True)
    return ChannelTaskSettings(settings, default_model='platform-a', allowed_rooms=[linked[5]], **kwargs)


def test_absent_settings_use_explicit_platform_default(ai):
    settings = scoped(ai)
    with settings.service.engine.connect() as conn:
        assert settings.planning_options(conn, ai[1][5])[0]['id']=='platform-a'
        assert settings._selected_row(conn, ai[1][5], {})['mode']=='platform'
        with pytest.raises(OrgError): settings.planning_options(conn, '!outside:test')


def test_custom_requires_trusted_entitlement_and_disabled_stays_disabled(ai):
    settings = scoped(ai)
    saved=save(ai)
    with settings.service.engine.connect() as conn:
        assert settings._row_or_default(conn, ai[1][5])['mode']=='platform'
    entitled=scoped(ai, custom_entitlement=lambda room:room==ai[1][5])
    with settings.service.engine.connect() as conn:
        assert entitled._row_or_default(conn, ai[1][5])['mode']=='custom'
    save(ai, saved['revision'], mode='disabled', endpoint='', model='', key='')
    with settings.service.engine.connect() as conn:
        assert settings.planning_options(conn, ai[1][5])==[]


def test_closed_dialogue_gateway_does_not_advertise_a_model(ai):
    settings=scoped(ai)
    settings.platform_factory.dialogue_enabled=False
    with settings.service.engine.connect() as conn:
        assert ChannelModels(settings, settings).options(conn, ai[1][5], '!channel:test', {})==[]


def test_new_personal_channels_require_explicit_host_opt_in(ai):
    with pytest.raises(ValueError):
        scoped(ai, personal_channels=True)
    from guduu_node_org.personal_ai_schema import metadata
    metadata.create_all(ai[0].service.engine)
    closed = scoped(ai, personal=True)
    opened = scoped(ai, personal=True, personal_channels=True)
    with closed.service.engine.connect() as conn:
        with pytest.raises(OrgError):
            closed._row_or_default(conn, '!new-personal:test')
        assert opened._row_or_default(conn, '!new-personal:test')['mode'] == 'platform'
