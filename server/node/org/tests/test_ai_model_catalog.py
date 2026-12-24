# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
import io
import json
import pytest
from guduu_node_org.ai_model_catalog import PublishedModels


def test_catalog_does_not_return_provider_details(monkeypatch):
    from types import SimpleNamespace
    data=dict(version=1,revision='revision',models=[dict(id='one',name='One',endpoint='private')],default_model='one')
    def opened(url,timeout):
        assert url=='https://catalog.example/api/ai-models/v1' and timeout==5
        return io.BytesIO(json.dumps(data).encode())
    monkeypatch.setattr('guduu_node_org.ai_model_catalog.build_opener',lambda *args: SimpleNamespace(open=opened))
    catalog=PublishedModels('https://catalog.example/api/ai-models/v1')
    assert catalog.read()==dict(catalog_available=True,platform_models=[dict(id='one',name='One')],platform_default='one',platform_revision='')
    data['models'].append(data['models'][0])
    assert not catalog.read()['catalog_available']


@pytest.mark.parametrize('url',['http://external.example','https://u:p@catalog.example','https://catalog.example?key=x','https://catalog.example:bad'])
def test_operator_url_restrictions(url):
    with pytest.raises(ValueError): PublishedModels(url)


def test_missing_unavailable_or_oversize_catalog_fails_closed(monkeypatch):
    from types import SimpleNamespace
    assert not PublishedModels().read()['catalog_available']
    monkeypatch.setattr('guduu_node_org.ai_model_catalog.build_opener',lambda *args: SimpleNamespace(open=lambda *a,**k:io.BytesIO(b'x'*65537)))
    assert not PublishedModels('https://catalog.example').read()['catalog_available']


def test_catalog_accepts_multiple_models_without_default(monkeypatch):
    from types import SimpleNamespace
    data = dict(version=1, revision='a' * 32,
                models=[dict(id='one', name='One'), dict(id='two', name='Two')], default_model='')
    monkeypatch.setattr('guduu_node_org.ai_model_catalog.build_opener',
                        lambda *args: SimpleNamespace(open=lambda *a, **k: io.BytesIO(json.dumps(data).encode())))
    catalog = PublishedModels('https://catalog.example/api/ai-models/v1')
    result = catalog.read()
    assert result['catalog_available']
    assert result['platform_default'] == ''
    assert result['platform_models'] == data['models']
    data['default_model'] = 'missing'
    assert not catalog.read()['catalog_available']


def test_catalog_planning_capabilities_are_bounded(monkeypatch):
    from types import SimpleNamespace
    data=dict(version=1,models=[dict(id='one',name='One'),dict(id='native',name='Native')],default_model='',planning_models=['one'])
    monkeypatch.setattr('guduu_node_org.ai_model_catalog.build_opener',lambda *a:SimpleNamespace(open=lambda *a,**k:io.BytesIO(json.dumps(data).encode())))
    catalog=PublishedModels('https://catalog.example')
    assert [m['planning_available'] for m in catalog.read()['platform_models']]==[True,False]
    data['planning_models']=['missing']
    assert not catalog.read()['catalog_available']
