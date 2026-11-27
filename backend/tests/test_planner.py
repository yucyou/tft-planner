import gzip
import json

from fastapi.testclient import TestClient
import pytest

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


@pytest.fixture
def with_snapshot(tmp_path):
    paths = {}
    for key, data in zip(('core', 'items', 'traits'), make_sources(), strict=True):
        paths[key] = tmp_path / (key + '.gz')
        with gzip.open(paths[key], 'wt', encoding='utf-8') as f:
            json.dump(data, f)
    paths['catalog'] = tmp_path / 'catalog.json'
    paths['catalog'].write_text(json.dumps({'entities': {
        'units': {key: {'name_cn': key} for key in 'abc'},
        'traits': {'mage': {'name_cn': '法师', 'breakpoints': [2, 3]}},
        'items': {'emblem': {'name_cn': '法师纹章', 'category': 'emblem'}},
    }}, ensure_ascii=False), encoding='utf-8')
    paths['static'] = tmp_path / 'static.js'
    paths['static'].write_text('window.__TFT_S18_STATIC__ = ' + json.dumps({
        'version': '18.7.0', 'units': [{'name': 'a', 'api_name': 'a', 'traits': ['法师']}], 'augments': {},
    }, ensure_ascii=False), encoding='utf-8')
    root = tmp_path / 'data'
    Store(root).import_maomi(paths)
    return TestClient(create_app(root))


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
