# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Sign-in region gate: offline, with the country lookup replaced."""
import time
from types import SimpleNamespace

import pytest
from helpers import Harness
from guduu_node_identity import create_app
from guduu_node_identity.region_gate import RegionGate, configuration
from guduu_node_identity.serve import SettingsError, build_app

COUNTRIES = {'203.0.113.7': 'IR', '198.51.100.9': 'US'}


class GatedHarness(Harness):
    def __init__(self, address):
        super().__init__()
        self.address = address
        gate = RegionGate(COUNTRIES.get, ['IR', 'KP'])
        self.app = create_app(self.settings, self.engine, self._edition(), clock=self.clock, region_gate=gate)
        self.client = self.app.test_client()

    def _edition(self):
        from guduu_editions import Capability, EditionAssembly
        return EditionAssembly('global', {Capability.IDENTITY_POLICY: self.policy, Capability.MESSAGE_DELIVERY: self.mailbox})

    def get(self, path, **kwargs):
        return super().get(path, environ_base={'REMOTE_ADDR': self.address}, **kwargs)

    def post(self, path, **kwargs):
        return super().post(path, environ_base={'REMOTE_ADDR': self.address}, **kwargs)


def events(h, kind):
    from sqlalchemy import select
    from guduu_node_identity import schema
    with h.engine.connect() as conn:
        return [dict(r._mapping) for r in conn.execute(select(schema.event).where(schema.event.c.kind == kind))]


def test_listed_country_cannot_request_a_code_or_authorize():
    h = GatedHarness('203.0.113.7')
    token = h.csrf()
    response = h.post('/login', data={'email': 'person@example.com', 'csrf': token})
    assert response.status_code == 403
    assert 'not available in your region' in response.get_data(as_text=True)
    assert h.mailbox.sent == []
    _, challenge = h.pkce()
    assert h.get(h.authorize_url(challenge)).status_code == 403
    rows = events(h, 'region_refused')
    assert [r['detail'] for r in rows] == ['IR', 'IR']
    assert all(r['ip_hash'] and r['ip_hash'] != '203.0.113.7' and r['subject'] == '' for r in rows)


def test_other_and_unknown_addresses_sign_in_normally():
    for address in ('198.51.100.9', '10.0.0.4'):
        h = GatedHarness(address)
        h.login('person@example.com')
        assert events(h, 'region_refused') == []


def test_reading_pages_is_not_refused():
    h = GatedHarness('203.0.113.7')
    assert h.get('/login').status_code == 200


class ProxyHarness(GatedHarness):
    def __init__(self):
        super().__init__('192.0.2.1')
        self.app = create_app(self.settings, self.engine, self._edition(), clock=self.clock,
                              region_gate=RegionGate(None, ['CN', 'HK', 'MO']))
        self.client = self.app.test_client()


@pytest.mark.parametrize('country,status', [('HK', 403), ('MO', 403), ('CN', 403), ('US', 302), ('TW', 302), ('XX', 302), (None, 302)])
def test_country_from_the_proxy_header(country, status):
    h = ProxyHarness()
    headers = {'X-GuDuu-Country': country} if country else {}
    response = h.post('/login', data={'email': 'person@example.com', 'csrf': h.csrf()}, headers=headers)
    assert response.status_code == status
    assert len(h.mailbox.sent) == (0 if status == 403 else 1)
    assert [r['detail'] for r in events(h, 'region_refused')] == ([country] if status == 403 else [])


def test_missing_proxy_header_is_reported_once(caplog):
    gate = RegionGate(None, ['CN'])
    assert gate.refused('192.0.2.1') is None and gate.refused('192.0.2.1') is None
    assert len(caplog.records) == 1


def test_not_an_address_is_not_treated_as_a_country():
    def lookup(address):
        raise ValueError('not an IP')
    assert RegionGate(lookup, ['IR']).refused('unix-socket') is None
    assert RegionGate(lookup, ['IR']).refused('') is None


def test_proxy_setting_is_accepted():
    assert configuration({'country_from_proxy': True, 'blocked_countries': ['HK']}) == {
        'country_database': None, 'blocked_countries': frozenset(['HK'])}


@pytest.mark.parametrize('value', [
    {'country_from_proxy': False, 'blocked_countries': ['IR']}, {'country_from_proxy': True},
    {'country_from_proxy': True, 'country_database': '/db.mmdb', 'blocked_countries': ['IR']},
    [], {'country_database': '/db.mmdb'}, {'country_database': 'db.mmdb', 'blocked_countries': ['IR']},
    {'country_database': '/db.mmdb', 'blocked_countries': []}, {'country_database': '/db.mmdb', 'blocked_countries': ['ir']},
    {'country_database': '/db.mmdb', 'blocked_countries': ['IR', 'IR']},
    {'country_database': '/db.mmdb', 'blocked_countries': ['IR'], 'extra': 1}])
def test_invalid_settings_are_refused(value):
    with pytest.raises(ValueError):
        configuration(value)


def test_unset_setting_is_off():
    assert configuration(None) is None


def test_country_database_age_and_type_are_checked(monkeypatch):
    from guduu_edition_global import geolite_country

    class Reader:
        def __init__(self, kind, built):
            self.closed = False
            self.meta = SimpleNamespace(database_type=kind, build_epoch=built)

        def metadata(self):
            return self.meta

        def get(self, address):
            return {'country': {'iso_code': 'IR'}, 'registered_country': {'iso_code': 'DE'}} if address == '203.0.113.7' else \
                {'registered_country': {'iso_code': 'IR'}}

        def close(self):
            self.closed = True

    now = time.time()
    for kind, built in (('GeoLite2-City', now), ('GeoLite2-Country', now - 46 * 86400)):
        reader = Reader(kind, built)
        monkeypatch.setattr(geolite_country.maxminddb, 'open_database', lambda path, mode, r=reader: r)
        with pytest.raises(ValueError):
            geolite_country.open_country_lookup('/db.mmdb')
        assert reader.closed
    monkeypatch.setattr(geolite_country.maxminddb, 'open_database', lambda path, mode: Reader('GeoLite2-Country', now))
    lookup = geolite_country.open_country_lookup('/db.mmdb')
    assert lookup('203.0.113.7') == 'IR'
    # Where the network is registered does not decide where the user is.
    assert lookup('198.51.100.9') is None


class RegionServeTests(__import__('unittest').TestCase):
    from test_serve import ServeTests as _base
    setUp = _base.setUp
    tearDown = _base.tearDown

    def test_configured_but_missing_or_invalid_database_stops_the_service(self):
        from sqlalchemy import create_engine
        from helpers import Mailbox
        for value in ({'country_database': self.tmp.name + '/missing.mmdb', 'blocked_countries': ['IR']},
                      {'country_database': self.tmp.name + '/missing.mmdb', 'blocked_countries': ['iran']}):
            with self.assertRaises(SettingsError):
                build_app({**self.config, 'region_gate': value}, message_delivery=Mailbox(), engine=create_engine('sqlite+pysqlite://'))

    def test_country_from_proxy_needs_a_trusted_proxy(self):
        from sqlalchemy import create_engine
        from sqlalchemy.pool import StaticPool
        from guduu_node_identity import schema
        from helpers import Mailbox
        gate = {'country_from_proxy': True, 'blocked_countries': ['HK']}
        for count, accepted in ((0, False), (1, True)):
            config = {**self.config, 'trusted_proxy_count': count, 'region_gate': gate}
            if accepted:
                engine = create_engine('sqlite+pysqlite://', poolclass=StaticPool, connect_args={'check_same_thread': False})
                schema.metadata.create_all(engine)
                build_app(config, message_delivery=Mailbox(), engine=engine)
            else:
                with self.assertRaisesRegex(SettingsError, 'trusted_proxy_count'):
                    build_app(config, message_delivery=Mailbox(), engine=create_engine('sqlite+pysqlite://'))
