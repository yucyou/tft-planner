import gzip
import json
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

import backend.app.sources as sources
import backend.app.storage as storage
from backend.app.main import create_app
from backend.app.sources import ImportError, decode_boards
from backend.app.storage import Store


def make_sources():
    meta = {'generation_id': 'abcdef123456', 'sourceGeneration': 'abc', 'sourceSha256': 'hash',
            'sampleCount': 3, 'patch': '18.7', 'matchCount': 3, 'rankGroups': [0]}
    core = {'meta': {**meta, 'schema': 'explorer-s18-participant-v7'},
            'dictionaries': {'units': ['a', 'b', 'c']}, 'rankGroupRecordIndices': {'0': [0, 2]},
            'records': [[8, 1, 8, [], [0, 2, 1, 2]], [8, 6, 8, [], [0, 2, 1, 2]],
                        [8, 2, 8, [], [0, 2, 2, 1]]]}
    items = {'meta': {**meta, 'schema': 'explorer-s18-participant-items-v2'},
             'items': ['emblem'], 'matchRecords': [0, 1, 2],
             'records': [[[1, [0]]], [[0, [0]]], [[1, [0]]]]}
    traits = {'meta': {**meta, 'schema': 'explorer-s18-participant-traits-v1'},
              'traits': ['mage'], 'records': [[0, 2], [0, 2], [0, 2]]}
    return core, items, traits


def write_sources(tmp_path):
    """写出一次导入所需的全部本地文件，图标字段与真实来源保持同样的相对路径格式。"""
    paths = {}
    for key, data in zip(('core', 'items', 'traits'), make_sources(), strict=True):
        paths[key] = tmp_path / (key + '.gz')
        with gzip.open(paths[key], 'wt', encoding='utf-8') as f:
            json.dump(data, f)
    paths['catalog'] = tmp_path / 'catalog.json'
    paths['catalog'].write_text(json.dumps({'entities': {
        'units': {key: {'name_cn': key, 'image': f'assets/generated/s18/units/18_{key}.avif'} for key in 'abc'},
        'traits': {'mage': {'name_cn': '法师', 'breakpoints': [2, 3],
                            'image': 'assets/generated/s18/traits/trait_1.svg'}},
        'items': {'emblem': {'name_cn': '法师纹章', 'category': 'emblem',
                             'image': 'assets/generated/s18/items/18_emblem.avif'}},
    }}, ensure_ascii=False), encoding='utf-8')
    paths['static'] = tmp_path / 'static.js'
    paths['static'].write_text('window.__TFT_S18_STATIC__ = ' + json.dumps({
        'version': '18.7.0',
        'units': [{'name': 'a', 'api_name': 'a', 'traits': ['法师'],
                   'icon': 'assets/generated/s18/units/18_a.avif'}],
        'augments': {'silver': [{'id': '18_test', 'name': '测试强化', 'desc': '【法师】获得加成。',
                                 'icon': 'assets/generated/s18/augments/18_test.avif'}]},
    }, ensure_ascii=False), encoding='utf-8')
    return paths


@pytest.fixture
def with_snapshot(tmp_path):
    root = tmp_path / 'data'
    Store(root).import_maomi(write_sources(tmp_path), download_images=False)
    client = TestClient(create_app(root))
    client.planner_root = root
    return client


def test_snapshot_rejects_mismatched_batch():
    core, items, traits = make_sources()
    items['meta']['generation_id'] = 'other'
    with pytest.raises(ImportError, match='批次不一致'):
        list(decode_boards(core, items, traits))


def test_emblems_keep_holder_and_rank_filters(with_snapshot):
    response = with_snapshot.get('/api/emblems/emblem?patch=18.7&rank=0&minimum=1')
    assert response.status_code == 200, response.text
    results = response.json()['results']
    assert [(r['holder'], r['avg_place']) for r in results] == [('b', 1.0), ('c', 2.0)]
    assert results[0]['trait_changes'][0]['after'] == 2
    assert with_snapshot.get('/api/emblems/emblem?rank=2').status_code == 422


def test_variants_only_count_requested_emblem_carrier(with_snapshot):
    selection = {'units': ['a', 'b'], 'locked': ['a'], 'level': 8, 'minimum': 1}
    all_boards = with_snapshot.post('/api/variants', json=selection)
    assert all_boards.status_code == 200, all_boards.text
    assert [(r['units'], r['samples']) for r in all_boards.json()['results']] == [
        (['a', 'b'], 2), (['a', 'c'], 1)]
    result = with_snapshot.post('/api/variants', json={**selection, 'emblem': 'emblem', 'carrier': 'b'})
    assert result.status_code == 200, result.text
    assert result.json()['results'][0]['avg_place'] == 1.0
    assert result.json()['emblem_stats_applied'] is True
    assert with_snapshot.post('/api/variants', json={
        **selection, 'required_trait': 'mage', 'trait_level': 3,
    }).json()['results'] == []


def test_import_tftable_keeps_pbe_and_infers_equipment_version(tmp_path):
    client = TestClient(create_app(tmp_path))
    for route, view in (
        ('/trends', {'versionDeltaWindowHint': '19.pbe.1126, 19.pbe.1120',
                     'compositionRows': [{'slug': 'comp', 'playRate': '5.0%'}]}),
        ('/items', {'emblems': [{'itemId': 'one', 'itemName': 'One', 'costBuckets': {}, 'compositions': []}]}),
    ):
        html = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({
            'page': route, 'props': {'pageProps': {'view': {**view, 'generatedAt': 'same'}}},
        }) + '</script>'
        result = client.post('/api/import/tftable', files={'file': ('test.html', html)})
        assert result.status_code == 200, result.text
        assert result.json()['patch'] == '19.pbe.1126'
        assert result.json()['environment'] == 'pbe'
    assert client.get('/api/state').json()['maomi'] is None


def test_saved_board_persists_and_deletes(with_snapshot):
    board = with_snapshot.post('/api/saved', json={'patch': '18.7', 'name': '我的棋盘', 'units': ['a']})
    assert board.status_code == 201, board.text
    assert with_snapshot.get('/api/state').json()['saved'] == [board.json()]
    assert with_snapshot.delete('/api/saved/' + str(board.json()['id'])).status_code == 204
    assert with_snapshot.get('/api/state').json()['saved'] == []


def test_catalog_carries_normalized_images(with_snapshot):
    payload = with_snapshot.get('/api/state').json()
    catalog = payload['maomi']['catalog']
    assert {row['id']: row['image'] for row in catalog['units']} == {
        'a': 's18/units/18_a.avif', 'b': 's18/units/18_b.avif', 'c': 's18/units/18_c.avif'}
    assert catalog['traits'][0]['image'] == 's18/traits/trait_1.svg'
    assert catalog['emblems'][0]['image'] == 's18/items/18_emblem.avif'
    assert catalog['augments'][0]['image'] == 's18/augments/18_test.avif'
    assert payload['media'] == {'total': 6, 'cached': 0}


def test_media_serves_cached_icon_and_blocks_escape(with_snapshot):
    root = with_snapshot.planner_root
    icon = root / 'media' / 's18' / 'units' / '18_a.avif'
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_bytes(b'icon-bytes')
    (root / 'outside.avif').write_bytes(b'secret')

    response = with_snapshot.get('/media/s18/units/18_a.avif')
    assert response.status_code == 200
    assert response.headers['cache-control'] == 'public, max-age=31536000, immutable'
    assert response.content == b'icon-bytes'
    assert with_snapshot.get('/media/s18/units/18_missing.avif').status_code == 404
    assert with_snapshot.get('/media/%2E%2E/outside.avif').status_code == 404
    assert with_snapshot.get('/media/%2E%2E/planner.sqlite3').status_code == 404


def test_import_survives_icon_download_failure(tmp_path, monkeypatch):
    def offline(*_args, **_kwargs):
        raise OSError('offline')

    monkeypatch.setattr(storage, 'fetch_asset', offline)
    snapshot = Store(tmp_path / 'data').import_maomi(write_sources(tmp_path))
    assert snapshot['media'] == {'total': 6, 'cached': 0}
    assert snapshot['catalog']['units'][0]['image']



def test_media_accepts_avif_with_generic_content_type(tmp_path, monkeypatch):
    avif = bytes.fromhex('000000186674797061766966000000006d69663161766966')
    response = BytesIO(avif)
    response.headers = SimpleNamespace(get_content_type=lambda: 'application/octet-stream')
    monkeypatch.setattr(sources, 'urlopen', lambda *_args, **_kwargs: response)
    target = tmp_path / 'ahri.avif'

    sources.fetch_asset('s18/units/ahri.avif', target)

    assert target.read_bytes() == avif
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize(('name', 'payload'), [
    ('fake.avif', b'<!doctype html><p>maintenance</p>'),
    ('fake.svg', b'<svg xmlns="http://www.w3.org/2000/svg"><script /></svg>'),
])
def test_media_rejects_invalid_or_active_images(tmp_path, monkeypatch, name, payload):
    response = BytesIO(payload)
    response.headers = SimpleNamespace(get_content_type=lambda: 'image/svg+xml')
    monkeypatch.setattr(sources, 'urlopen', lambda *_args, **_kwargs: response)
    with pytest.raises(ImportError):
        sources.fetch_asset('s18/units/' + name, tmp_path / name)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(('path', 'normalized'), [
    ('/assets/generated/s18/units/18_a.avif', 's18/units/18_a.avif'),
    ('s18/units/18_a.avif', 's18/units/18_a.avif'),
    ('s18/../private.avif', None),
    (r's18\..\private.avif', None),
    ('s18/%2e%2e/private.avif', None),
])
def test_normalize_media_path(path, normalized):
    assert sources.normalize_image(path) == normalized


def test_refresh_updates_legacy_catalog_and_serves_icon(with_snapshot, tmp_path, monkeypatch):
    store = Store(with_snapshot.planner_root)
    snapshot = store.maomi('18.7')
    snapshot.pop('media', None)
    for group in ('units', 'traits', 'emblems', 'augments'):
        for row in snapshot['catalog'][group]:
            row.pop('image', None)
    store.publish('maomi', 'explorer', snapshot['patch'], snapshot)
    paths = write_sources(tmp_path)

    def fetch(part, output):
        output.write_bytes(paths[part].read_bytes())

    monkeypatch.setattr(storage, 'fetch_maomi', fetch)
    monkeypatch.setattr(storage, 'fetch_asset', lambda _relative, target: target.write_bytes(b'icon-bytes'))
    before = store.active_board_file(snapshot).read_bytes()
    response = with_snapshot.post('/api/media/refresh')

    assert response.status_code == 200
    assert response.json() == {'snapshots': 1, 'patched': 1, 'media': {'total': 6, 'cached': 6}}
    state = with_snapshot.get('/api/state').json()['maomi']
    assert state['generation'] == snapshot['generation']
    assert state['imported_at'] == snapshot['imported_at']
    assert state['samples'] == snapshot['samples']
    assert store.active_board_file(snapshot).read_bytes() == before
    assert with_snapshot.get('/media/' + state['catalog']['units'][0]['image']).content == b'icon-bytes'


def test_refresh_does_not_republish_superseded_generation(with_snapshot, tmp_path, monkeypatch):
    store = Store(with_snapshot.planner_root)
    old = store.maomi('18.7')
    new = deepcopy(old)
    new.update(generation='cccccccccccc', samples=old['samples'] + 5)
    old['catalog']['units'][0].pop('image', None)
    store.publish('maomi', 'explorer', old['patch'], old)
    paths = write_sources(tmp_path)

    def fetch(part, output):
        output.write_bytes(paths[part].read_bytes())
        if part == 'static':
            store.publish('maomi', 'explorer', new['patch'], new)

    monkeypatch.setattr(storage, 'fetch_maomi', fetch)
    monkeypatch.setattr(storage, 'fetch_asset', lambda _relative, target: target.write_bytes(b'icon-bytes'))

    response = with_snapshot.post('/api/media/refresh')

    assert response.status_code == 200
    assert response.json()['patched'] == 0
    current = store.maomi('18.7')
    assert current['generation'] == new['generation']
    assert current['samples'] == new['samples']
