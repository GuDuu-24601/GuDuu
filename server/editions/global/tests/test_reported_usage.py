# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
from types import SimpleNamespace
from guduu_edition_global.reported_usage import call_with_usage


def test_legacy_transport_remains_unknown():
    provider=SimpleNamespace(factory=SimpleNamespace(transport=SimpleNamespace(post=lambda *a:{'state':'succeeded'})),reported_usage={'stale':True})
    assert call_with_usage(provider,'https://gateway.example/call',{})=={'state':'succeeded'}
    assert provider.reported_usage is None


def test_negotiated_usage_belongs_to_this_provider_call():
    usage=dict(input_tokens=8,output_tokens=2,total_tokens=10)
    provider=SimpleNamespace(factory=SimpleNamespace(transport=SimpleNamespace(post_with_usage=lambda *a:({'state':'uncertain'},usage))))
    assert call_with_usage(provider,'https://gateway.example/call',{})=={'state':'uncertain'}
    assert provider.reported_usage==usage
