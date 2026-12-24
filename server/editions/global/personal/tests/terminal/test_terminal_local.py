# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""Device status reports cannot authorize execution or leak LAN pairing secrets."""
import pytest
from guduu_personal.catalog import native_capabilities as native
from test_native_capabilities import surface


@pytest.mark.parametrize('platform,status', [('mac_catalyst','idle'), ('mac_catalyst','running'), ('mac_catalyst','sharing'), ('ios','idle'), ('ios','connected'), ('ipados','connected')])
def test_local_terminal_state(platform,status):
    value=surface();value['platform']=platform
    value['terminal_local']={'version':1,'status':status}
    assert native.clean(value)==value
    assert 'no cloud computer' in native.prompt(value)


@pytest.mark.parametrize('state', [{'version':True,'status':'idle'}, {'version':1,'status':'running','key':'fixture'}, {'version':1,'status':'cloud_connected'}])
def test_invalid_reports(state):
    value=surface();value['terminal_local']=state
    with pytest.raises(ValueError):native.clean(value)


def test_phone_cannot_claim_local_execution():
    value=surface();value['platform']='ios';value['terminal_local']={'version':1,'status':'running'}
    with pytest.raises(ValueError):native.clean(value)
