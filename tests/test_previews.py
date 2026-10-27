import pathlib
import sqlite3
from collections.abc import Iterator

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from clash_sub_manager.api import create_app


@pytest.fixture
def client(tmp_path: pathlib.Path) -> Iterator[TestClient]:
    app = create_app(db_url=f'sqlite:///{tmp_path / "previews.db"}')
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def upstream_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    async def upstream_get(_self: httpx.AsyncClient, url: str) -> httpx.Response:
        calls.append(url)
        return httpx.Response(
            200,
            text='trojan://secret@example.com:443#Cached\ntrojan://other@example.org:443#Excluded',
            request=httpx.Request('GET', url),
        )

    monkeypatch.setattr(httpx.AsyncClient, 'get', upstream_get)
    return calls


def _preview_payload(endpoint: str, source: dict[str, object]) -> dict[str, object]:
    return source if endpoint == '/convert' else {'configs': [source]}


@pytest.mark.parametrize('endpoint', ['/convert', '/merge'])
def test_saved_subscription_preview_uses_manually_updated_cache(
    client: TestClient,
    upstream_calls: list[str],
    endpoint: str,
) -> None:
    created = client.post(
        '/subscriptions',
        json={
            'name': 'remote',
            'url': 'https://example.com/subscription',
            'excluded_node_names': ['Excluded'],
        },
    )
    assert created.status_code == 201
    subscription_id = created.json()['id']
    updated = client.post(f'/subscriptions/{subscription_id}/update')
    assert updated.status_code == 200
    assert updated.json()['last_updated_at'] is not None
    assert upstream_calls == ['https://example.com/subscription']

    for _ in range(2):
        response = client.post(endpoint, json=_preview_payload(endpoint, {'subscription_id': subscription_id}))
        assert response.status_code == 200
        document = yaml.safe_load(response.json()['content'])
        assert [proxy['name'] for proxy in document['proxies']] == ['Cached']
        assert document['proxy-groups'][0]['proxies'] == ['Cached', 'DIRECT']
    assert upstream_calls == ['https://example.com/subscription']


@pytest.mark.parametrize('endpoint', ['/convert', '/merge'])
@pytest.mark.parametrize(
    'source',
    [
        {'url': 'https://example.com/subscription'},
        {'content': 'trojan://secret@example.com:443#Inline', 'url': 'https://example.com/subscription'},
        {'content': 'trojan://secret@example.com:443#Inline', 'proxy': 'http://127.0.0.1:7890'},
        {'content': 'trojan://secret@example.com:443#Inline', 'headers': {'User-Agent': 'preview'}},
        {'content': 'trojan://secret@example.com:443#Inline', 'follow_redirects': False},
        {'content': 'trojan://secret@example.com:443#Inline', 'timeout_seconds': 10},
    ],
)
def test_preview_rejects_network_parameters_without_fetching(
    client: TestClient,
    upstream_calls: list[str],
    endpoint: str,
    source: dict[str, object],
) -> None:
    response = client.post(endpoint, json=_preview_payload(endpoint, source))
    assert response.status_code == 422
    assert upstream_calls == []


@pytest.mark.parametrize('endpoint', ['/convert', '/merge'])
def test_inline_preview_preserves_template_without_fetching(
    client: TestClient,
    upstream_calls: list[str],
    endpoint: str,
) -> None:
    payload = _preview_payload(endpoint, {'content': 'trojan://secret@example.com:443#Inline'})
    payload['template'] = {
        'proxy-groups': [{'name': 'Preview', 'type': 'select', 'proxies': ['__all_proxies__', 'DIRECT']}],
        'rules': ['MATCH,Preview'],
    }
    response = client.post(endpoint, json=payload)
    assert response.status_code == 200
    document = yaml.safe_load(response.json()['content'])
    assert [proxy['name'] for proxy in document['proxies']] == ['Inline']
    assert document['proxy-groups'][0]['name'] == 'Preview'
    assert document['proxy-groups'][0]['proxies'] == ['Inline', 'DIRECT']
    assert document['rules'] == ['MATCH,Preview']
    assert upstream_calls == []


@pytest.mark.parametrize('endpoint', ['/convert', '/merge'])
@pytest.mark.parametrize('cached_content', [None, '', ' \n '])
def test_remote_preview_without_cached_nodes_returns_empty_config(
    client: TestClient,
    upstream_calls: list[str],
    tmp_path: pathlib.Path,
    endpoint: str,
    cached_content: str | None,
) -> None:
    created = client.post('/subscriptions', json={'name': 'empty', 'url': 'https://example.com/subscription'})
    assert created.status_code == 201
    subscription_id = created.json()['id']
    with sqlite3.connect(tmp_path / 'previews.db') as db:
        db.execute('UPDATE subscriptions SET cached_content = ? WHERE id = ?', (cached_content, subscription_id))

    response = client.post(endpoint, json=_preview_payload(endpoint, {'subscription_id': subscription_id}))
    assert response.status_code == 200
    document = yaml.safe_load(response.json()['content'])
    assert document['proxies'] == []
    assert document['proxy-groups'][0]['proxies'] == ['DIRECT']
    assert upstream_calls == []


@pytest.mark.parametrize('endpoint', ['/convert', '/merge'])
def test_preview_missing_subscription_returns_not_found(
    client: TestClient,
    upstream_calls: list[str],
    endpoint: str,
) -> None:
    response = client.post(endpoint, json=_preview_payload(endpoint, {'subscription_id': 999999}))
    assert response.status_code == 404
    assert response.json()['detail'] == 'subscription not found'
    assert upstream_calls == []


@pytest.mark.parametrize('endpoint', ['/convert', '/merge'])
@pytest.mark.parametrize(
    'source',
    [
        {},
        {'content': ' '},
        {'subscription_id': 0},
        {'subscription_id': 1, 'content': 'trojan://secret@example.com:443#Inline'},
        {'subscription_id': 1, 'content': ''},
    ],
)
def test_preview_requires_exactly_one_valid_source(
    client: TestClient,
    upstream_calls: list[str],
    endpoint: str,
    source: dict[str, object],
) -> None:
    response = client.post(endpoint, json=_preview_payload(endpoint, source))
    assert response.status_code == 422
    assert upstream_calls == []


@pytest.mark.parametrize('endpoint', ['/convert', '/merge'])
def test_saved_inline_subscription_preview_uses_saved_content(
    client: TestClient,
    upstream_calls: list[str],
    endpoint: str,
) -> None:
    created = client.post(
        '/subscriptions',
        json={
            'name': 'inline',
            'content': 'trojan://secret@example.com:443#SavedInline',
        },
    )
    assert created.status_code == 201
    response = client.post(endpoint, json=_preview_payload(endpoint, {'subscription_id': created.json()['id']}))
    assert response.status_code == 200
    document = yaml.safe_load(response.json()['content'])
    assert [proxy['name'] for proxy in document['proxies']] == ['SavedInline']
    assert upstream_calls == []


def test_merge_preview_skips_empty_cache_and_keeps_inline_nodes(
    client: TestClient,
    upstream_calls: list[str],
) -> None:
    created = client.post('/subscriptions', json={'name': 'empty', 'url': 'https://example.com/subscription'})
    assert created.status_code == 201
    response = client.post(
        '/merge',
        json={
            'configs': [
                {'subscription_id': created.json()['id']},
                {'content': 'trojan://secret@example.com:443#Inline'},
            ],
        },
    )
    assert response.status_code == 200
    document = yaml.safe_load(response.json()['content'])
    assert [proxy['name'] for proxy in document['proxies']] == ['Inline']
    assert upstream_calls == []
