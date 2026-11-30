import gzip
import json
import math
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen
from xml.etree import ElementTree


class ImportError(ValueError):
    pass


MAOMI = {
    'core': 'https://maomitft.com/data/s18/explorer_records.json.gz',
    'items': 'https://maomitft.com/data/s18/explorer_record_items.json.gz',
    'traits': 'https://maomitft.com/data/s18/explorer_record_traits.json.gz',
    'catalog': 'https://maomitft.com/data/s18/analytics_entities.json',
    'static': 'https://maomitft.com/tft_s18_data.js',
    'overview': 'https://maomitft.com/data/s18/overview_boot_current.js',
    'ratings': 'https://api.maomitft.com/api/augment-ratings/public?set_number=18&limit=200&offset=0',
}
NEXT_DATA = re.compile(r'<script\b[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', re.S)
MAX_RAW_BYTES = 160 * 1024 * 1024
IMAGE_BASE = 'https://maomitft.com/assets/generated/'
IMAGE_PREFIX = 'assets/generated/'
IMAGE_TYPES = {'.avif': 'image/avif', '.webp': 'image/webp', '.png': 'image/png',
               '.svg': 'image/svg+xml', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}
MAX_IMAGE_BYTES = 2 * 1024 * 1024
IMAGE_PATH = re.compile(r'[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*/[A-Za-z0-9_.-]+')
SVG_NAMESPACE = '{http://www.w3.org/2000/svg}'
STATIC_SVG_TAGS = {
    SVG_NAMESPACE + tag for tag in (
        'svg', 'g', 'defs', 'path', 'circle', 'ellipse', 'line', 'polygon', 'polyline', 'rect',
        'linearGradient', 'radialGradient', 'stop', 'clipPath', 'mask', 'use', 'symbol', 'title', 'desc',
    )
}


def fetch_maomi(part: str, target: Path) -> None:
    request = Request(MAOMI[part], headers={'User-Agent': 'TFTPlanner/0.1 (personal snapshot import)'})
    with urlopen(request, timeout=30) as response, target.open('wb') as out:
        size = 0
        while chunk := response.read(128 * 1024):
            size += len(chunk)
            if size > 32 * 1024 * 1024:
                raise ImportError('猫咪 TFT 数据文件超出大小限制')
            out.write(chunk)


def static_svg(data: bytes) -> bool:
    try:
        markup = data.decode('utf-8-sig')
        if '<!DOCTYPE' in markup or '<?xml-stylesheet' in markup:
            return False
        root = ElementTree.fromstring(markup)
    except (UnicodeError, ElementTree.ParseError):
        return False
    if root.tag != SVG_NAMESPACE + 'svg':
        return False
    for element in root.iter():
        if element.tag not in STATIC_SVG_TAGS:
            return False
        for key, value in element.attrib.items():
            key = key.rsplit('}', 1)[-1].lower()
            if key.startswith('on') or key in {'base', 'src'} or (key == 'href' and not value.startswith('#')):
                return False
    return True


def matches_image_format(data: bytes, suffix: str) -> bool:
    if suffix == '.avif':
        box_end = int.from_bytes(data[:4], 'big')
        if not 16 <= box_end <= len(data) or data[4:8] != b'ftyp':
            return False
        brands = [data[8:12], *(data[i:i + 4] for i in range(16, box_end, 4))]
        return any(brand in (b'avif', b'avis') for brand in brands)
    if suffix == '.webp':
        return data[:4] == b'RIFF' and data[8:12] == b'WEBP'
    if suffix == '.png':
        return data.startswith(b'\x89PNG\r\n\x1a\n')
    if suffix in ('.jpg', '.jpeg'):
        return data.startswith(b'\xff\xd8\xff')
    return suffix == '.svg' and static_svg(data)


def fetch_asset(relative: str, target: Path) -> None:
    suffix = target.suffix.lower()
    if normalize_image(relative) != relative or Path(relative).suffix.lower() != suffix:
        raise ImportError('图标路径或扩展名无效')
    request = Request(IMAGE_BASE + relative, headers={'User-Agent': 'TFTPlanner/0.1 (personal snapshot import)'})
    with urlopen(request, timeout=20) as response:
        data = response.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ImportError('图标文件超出大小限制')
    if not matches_image_format(data, suffix):
        raise ImportError('图标内容与扩展名不符')
    out = NamedTemporaryFile(dir=target.parent, prefix='.icon-', suffix='.part', delete=False)
    partial = Path(out.name)
    try:
        with out:
            out.write(data)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def read_gzip(path: Path) -> dict:
    with gzip.open(path, 'rb') as source:
        data = source.read(MAX_RAW_BYTES + 1)
    if len(data) > MAX_RAW_BYTES:
        raise ImportError('解压后的数据文件超出大小限制')
    return json.loads(data)


def parse_assignment(path: Path, variable: str) -> dict:
    text = path.read_text(encoding='utf-8-sig')
    match = re.search(r'window\.' + re.escape(variable) + r'\s*=\s*', text)
    if not match:
        raise ImportError('未找到赛季静态资料')
    result, _ = json.JSONDecoder().raw_decode(text, match.end())
    return result


def normalize_image(value) -> str | None:
    if not isinstance(value, str):
        return None
    path = value.strip().removeprefix('/').removeprefix(IMAGE_PREFIX)
    if not IMAGE_PATH.fullmatch(path):
        return None
    return path if Path(path).suffix.lower() in IMAGE_TYPES else None


def image_map(assets: dict, static: dict) -> dict:
    """按实体 id 汇总图标路径，供已有快照回填使用。"""
    mapping = {}
    entities = assets.get('entities', {}) if isinstance(assets, dict) else {}
    for group in ('units', 'traits', 'items'):
        for key, val in entities.get(group, {}).items():
            if found := normalize_image(val.get('image')):
                mapping[key] = found
    for row in static.get('units', []):
        icon = normalize_image(row.get('icon'))
        for key in (row.get('api_name'), row.get('name')):
            if icon and key and key not in mapping:
                mapping[key] = icon
    for rows in static.get('augments', {}).values():
        for row in rows:
            if found := normalize_image(row.get('icon')):
                mapping[row['id']] = found
    return mapping


def id_key(value: str) -> str:
    return re.sub(r'[^a-z0-9]', '', value.lower())


def parse_catalog(assets: dict, static: dict, overview: dict, ratings: list) -> dict:
    entities = assets['entities']
    traits = {key: {'id': key, 'name': val['name_cn'], 'breakpoints': val.get('breakpoints', []),
                    'image': normalize_image(val.get('image'))}
              for key, val in entities['traits'].items()}
    trait_names = {row['name']: key for key, row in traits.items()}
    units = {key: {'id': key, 'name': val['name_cn'], 'cost': val.get('cost'), 'traits': [],
                   'image': normalize_image(val.get('image'))}
             for key, val in entities['units'].items()}
    by_name = {}
    for key, val in units.items():
        by_name.setdefault(val['name'], []).append(key)
    units_by_id = {id_key(key): key for key in units}
    for row in static['units']:
        name = row['name']
        matches = by_name.get(name, [])
        exact = units_by_id.get(id_key(row['api_name']))
        key = exact or (matches[0] if len(matches) == 1 else None)
        if not key:
            continue
        unit_traits = row.get('traits', []) + row.get('classes', [])
        units[key]['traits'] = list(dict.fromkeys(trait_names[t] for t in unit_traits if t in trait_names))
        units[key]['ability'] = row.get('abilityName', '')
        units[key]['image'] = units[key]['image'] or normalize_image(row.get('icon'))
    # 检索用运行时标识与静态目录可能不一样。只按明确的目录映射补齐技能和羁绊。
    for board in overview.get('data', []):
        for row in board.get('units', []):
            key = row.get('api_name')
            if key in units and not units[key]['traits']:
                units[key]['traits'] = [t for t in row.get('traits', []) if t in traits]
    emblems = []
    for key, val in entities['items'].items():
        if val.get('category') == 'emblem':
            name = val['name_cn']
            emblems.append({'id': key, 'name': name, 'trait': trait_names.get(name.removesuffix('纹章')),
                            'image': normalize_image(val.get('image'))})
    ratings_by_id = {}
    for row in ratings:
        key = id_key(str(row.get('augment_id', '')))
        if key and row.get('final_tier') in ('S', 'A', 'B', 'C', 'D'):
            ratings_by_id.setdefault(key, []).append({'tier': row['final_tier'], 'stage': row.get('stage')})
    augments = []
    for rarity, rows in static['augments'].items():
        for row in rows:
            name, description = row['name'], row.get('desc', '')
            parsed_traits = [key for key, v in traits.items() if f"【{v['name']}】" in description]
            augments.append({'id': row['id'], 'name': name, 'rarity': rarity, 'description': description,
                             'traits': parsed_traits, 'ratings': ratings_by_id.get(id_key(row['id']), []),
                             'image': normalize_image(row.get('icon'))})
    templates = []
    template_items = {}
    for board in overview.get('data', []):
        known_units = [row for row in board.get('units', []) if row.get('api_name') in units]
        if not known_units:
            continue
        carry = next((row for row in known_units if row.get('is_mc')), None)
        item_stats = (carry or {}).get('items') or {}
        carry_items = [key for key in item_stats if key in entities['items'] and isinstance(item_stats[key], dict)]
        carry_items.sort(key=lambda key: number(item_stats[key].get('play_rate')) or 0, reverse=True)
        carry_items = carry_items[:3]
        for key in carry_items:
            item = entities['items'][key]
            template_items[key] = {'id': key, 'name': item['name_cn'], 'image': normalize_image(item.get('image'))}
        templates.append({'name': board['name'], 'units': list(dict.fromkeys(row['api_name'] for row in known_units)),
                          'carry': carry['api_name'] if carry else None, 'carry_items': carry_items,
                          'samples': board.get('count'), 'avg_place': board.get('avgRank'),
                          'top4': board.get('top4Rate'), 'win_rate': board.get('top1Rate'),
                          'population': board.get('display_population'), 'source': 'maomi'})
    return {'units': list(units.values()), 'traits': list(traits.values()), 'emblems': emblems,
            'augments': augments, 'templates': templates, 'items': list(template_items.values())}


def version_env(patch: str) -> str:
    return 'pbe' if 'pbe' in patch.lower() else 'live' if patch else 'unknown'


def number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        val = float(str(value).strip().rstrip('%'))
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return val / 100 if isinstance(value, str) and value.strip().endswith('%') else val


def parse_tftable(html: str, patch_override: str = '') -> dict:
    match = NEXT_DATA.search(html)
    if not match:
        raise ImportError('没有找到 TFTable 页面数据，请导入完整网页 HTML')
    payload = json.loads(match[1])
    props = payload['props']['pageProps']
    route = payload.get('page')
    view = props.get('view', {})
    patch = str(view.get('patch') or view.get('versionDeltaWindowHint', '').split(',')[0]).strip()
    patch = patch or patch_override
    result = {'route': route, 'patch': patch, 'environment': version_env(patch),
              'generated_at': view.get('generatedAt'), 'comps': [], 'emblems': []}
    if route in ('/trends', '/comps'):
        joined = {}
        for field in ('compositionRows', 'compositionSummaries', 'compositionTrendUp',
                      'compositionTrendDown', 'winshareTrendUp', 'winshareTrendDown'):
            for row in view.get(field, []):
                slug = row.get('slug')
                if not slug:
                    continue
                data = joined.setdefault(slug, {'id': slug, 'name': row.get('name') or slug})
                for raw, target in (('avgPlacementValue', 'avg_place'), ('avgPlacement', 'avg_place'),
                                    ('playRate', 'play_rate'), ('winShare', 'win_share'),
                                    ('top4Share', 'top4_share')):
                    if (value := number(row.get(raw))) is not None:
                        data[target] = value
                if 'trendDelta' in row:
                    data['trend_delta'] = number(row['trendDelta'])
                elif (delta := row.get('avgPlacementDelta')) and 'trend_delta' not in data:
                    data['trend_delta'] = number(delta.get('value'))
        result['comps'] = list(joined.values())
    elif route == '/items':
        for item in view.get('emblems', []):
            result['emblems'].append({
                'id': item['itemId'], 'name': item['itemName'],
                'units': [{'id': row['unitId'], 'cost': int(cost), 'necessity': number(row.get('necessity')),
                           'avg_place': number(row.get('avgPlacement'))}
                          for cost, rows in item.get('costBuckets', {}).items() for row in rows],
                'comps': [{'id': comp['slug'], 'name': comp.get('name') or comp['slug']}
                          for comp in item.get('compositions', [])],
            })
    else:
        raise ImportError('支持导入 TFTable 的 /trends、/comps 和 /items 页面')
    if not result['comps'] and not result['emblems']:
        raise ImportError('该 TFTable 页面没有可导入的阵容或转职结果')
    return result


def decode_boards(core: dict, item_doc: dict, trait_doc: dict):
    meta = core['meta']
    if meta.get('schema') not in ('explorer-s18-participant-v7', 'explorer-s18-participant-v8'):
        raise ImportError('当前只支持猫咪 TFT S18 对局格式 v7、v8')
    if item_doc['meta'].get('schema') != 'explorer-s18-participant-items-v2' or (
        trait_doc['meta'].get('schema') != 'explorer-s18-participant-traits-v1'
    ):
        raise ImportError('猫咪 TFT 装备或羁绊文件使用了未知格式')
    batch_fields = ('generation_id', 'sourceGeneration', 'sourceSha256', 'sampleCount')
    for doc in (item_doc, trait_doc):
        if any(not meta.get(key) or doc['meta'].get(key) != meta[key] for key in batch_fields):
            raise ImportError('猫咪 TFT 对局、装备、羁绊数据批次不一致')
    match_ids = item_doc['matchRecords']
    count = meta['sampleCount']
    if type(count) is not int or not 0 < count <= 1_500_000 or any(
        len(records) != count for records in (core['records'], item_doc['records'], trait_doc['records'], match_ids)
    ):
        raise ImportError('猫咪 TFT 样本数量校验失败')
    dictionaries = core['dictionaries']
    units, item_ids, trait_ids = dictionaries['units'], item_doc['items'], trait_doc['traits']
    patches = dictionaries.get('patches') if meta['schema'].endswith('v8') else None
    ranks = {}
    for group, indexes in core.get('rankGroupRecordIndices', {}).items():
        group = int(group)
        for index in indexes:
            ranks[index] = ranks.get(index, 0) | (1 << group)

    def val(values, index):
        if type(index) is not int or not 0 <= index < len(values):
            raise ImportError('猫咪 TFT 记录字典下标无效')
        return values[index]

    for index, (row, items, traits, match_id) in enumerate(zip(
        core['records'], item_doc['records'], trait_doc['records'], match_ids, strict=True
    )):
        if len(row) != (6 if patches else 5) or not 1 <= row[1] <= 8 or len(row[4]) % 2 or len(traits) % 2:
            raise ImportError('猫咪 TFT 对局记录格式无效')
        patch = val(patches, row[5]) if patches and row[5] >= 0 else meta['patch']
        units_on_board = [val(units, unit) for unit in row[4][::2]]
        worn = [{'unit_id': val(units_on_board, pos), 'item_id': val(item_ids, item)}
                for pos, worn_items in items for item in worn_items]
        if not units_on_board or type(match_id) is not int or match_id < 0:
            raise ImportError('猫咪 TFT 棋盘或对局编号无效')
        yield {'patch': patch, 'match_id': match_id, 'placement': row[1], 'level': row[2],
               'window_mask': row[0], 'rank': ranks.get(index, 0), 'unit_ids': sorted(set(units_on_board)),
               'wearers': worn, 'traits': [{'trait_id': val(trait_ids, t), 'tier': n}
                                          for t, n in zip(traits[::2], traits[1::2], strict=True)]}
