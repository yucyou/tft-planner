import json
import logging
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

import duckdb

from .sources import (ImportError, decode_boards, fetch_asset, fetch_maomi, image_map, normalize_image,
                      parse_assignment, parse_catalog, read_gzip)

LOG = logging.getLogger('tft-planner.storage')
MEDIA_GROUPS = ('units', 'traits', 'emblems', 'augments', 'items')

BOARD_COLUMNS = (
    "{'patch':'VARCHAR','match_id':'INTEGER','placement':'UTINYINT','level':'UTINYINT',"
    "'window_mask':'UTINYINT','rank':'UTINYINT','unit_ids':'VARCHAR[]',"
    "'wearers':'STRUCT(unit_id VARCHAR, item_id VARCHAR)[]',"
    "'traits':'STRUCT(trait_id VARCHAR, tier INTEGER)[]'}"
)
LOCAL_NAMES = {
    'core': 'explorer_records.json.gz', 'items': 'explorer_record_items.json.gz',
    'traits': 'explorer_record_traits.json.gz', 'catalog': 'analytics_entities.json',
    'static': 'tft_s18_data.js', 'overview': 'overview_boot_current.js',
    'ratings': 'augment_ratings.json',
}


def utc_now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.snapshots = self.root / 'snapshots'
        self.media = self.root / 'media'
        self.snapshots.mkdir(exist_ok=True)
        self.media.mkdir(exist_ok=True)
        with self.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS sources (
                    source TEXT NOT NULL, route TEXT NOT NULL, patch TEXT NOT NULL,
                    payload TEXT NOT NULL, updated_at TEXT NOT NULL,
                    PRIMARY KEY (source, route, patch)
                );
                CREATE TABLE IF NOT EXISTS saved_boards (
                    id INTEGER PRIMARY KEY, patch TEXT NOT NULL, name TEXT NOT NULL,
                    units TEXT NOT NULL, saved_at TEXT NOT NULL
                );
            ''')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.root / 'planner.sqlite3')
        try:
            with db:
                yield db
        finally:
            db.close()

    def publish(self, source: str, route: str, patch: str, data: dict):
        with self.db() as db:
            db.execute('INSERT OR REPLACE INTO sources VALUES (?, ?, ?, ?, ?)',
                       (source, route, patch, json.dumps(data, ensure_ascii=False), utc_now()))

    def sources(self, source: str):
        with self.db() as db:
            rows = db.execute('SELECT payload FROM sources WHERE source=? ORDER BY updated_at DESC', (source,))
            return [json.loads(payload) for payload, in rows]

    def maomi(self, patch: str = ''):
        return next((row for row in self.sources('maomi') if not patch or row['patch'] == patch), None)

    def active_board_file(self, snapshot: dict) -> Path:
        return self.snapshots / snapshot['generation'] / 'boards.parquet'

    def import_maomi(self, paths: dict, download_images: bool = True) -> dict:
        core = read_gzip(paths['core'])
        meta = core['meta']
        generation = str(meta.get('generation_id', ''))
        if not re.fullmatch('[a-fA-F0-9]{12,128}', generation):
            raise ImportError('猫咪 TFT 批次编号格式无效')
        patch = str(meta.get('patch', ''))
        if not re.fullmatch(r'18\.\d+[a-z]?', patch):
            raise ImportError('当前只支持猫咪 TFT S18 正式服快照格式')
        item_doc, trait_doc = read_gzip(paths['items']), read_gzip(paths['traits'])
        ratings = json.loads(paths['ratings'].read_text(encoding='utf-8-sig')).get('rows', []) if 'ratings' in paths else []
        static = parse_assignment(paths['static'], '__TFT_S18_STATIC__')
        static_version = str(static.get('version', ''))
        if not re.search(r'(?<!\d)' + re.escape(patch) + r'(?!\d)', static_version):
            raise ImportError('赛季资料与对局快照版本不一致')
        overview = parse_assignment(paths['overview'], '__TFT_S18_OVERVIEW_BOOT__') if 'overview' in paths else {}
        if str(overview.get('sourceMeta', {}).get('patch')) != patch:
            overview = {}
        assets = json.loads(paths['catalog'].read_text(encoding='utf-8-sig'))
        catalog = parse_catalog(assets, static, overview, ratings)
        board_rows = decode_boards(core, item_doc, trait_doc)
        first_board = next(board_rows)
        final_dir = self.snapshots / generation
        if not (final_dir / 'boards.parquet').is_file():
            with TemporaryDirectory(dir=self.snapshots) as dirname:
                staging = Path(dirname)
                rows = staging / 'boards.ndjson'
                with rows.open('w', encoding='utf-8', newline='\n') as out:
                    out.write(json.dumps(first_board, separators=(',', ':')) + '\n')
                    for board in board_rows:
                        out.write(json.dumps(board, separators=(',', ':')) + '\n')
                parquet = staging / 'boards.parquet'
                with duckdb.connect(config={'threads': '2', 'memory_limit': '768MB'}) as query:
                    relation = query.sql(
                        "SELECT * FROM read_json(?, format='newline_delimited', "
                        f'columns={BOARD_COLUMNS})', params=[str(rows)],
                    )
                    relation.write_parquet(str(parquet), compression='zstd')
                rows.unlink()
                final_dir.mkdir(exist_ok=True)
                parquet.replace(final_dir / parquet.name)
        media = self.cache_images(catalog) if download_images else {'total': 0, 'cached': 0}
        result = {'source': 'maomi', 'patch': patch, 'season': 18, 'environment': 'live',
                  'region': 'unknown', 'generation': generation, 'samples': meta['sampleCount'],
                  'matches': meta.get('matchCount'), 'generated_at': meta.get('generatedAt'),
                  'imported_at': utc_now(), 'rank_groups': [int(x) for x in meta.get('rankGroups', [])],
                  'media': media, 'catalog': catalog}
        self.publish('maomi', 'explorer', patch, result)
        return result

    def image_paths(self, catalog: dict) -> set[str]:
        return {relative for group in MEDIA_GROUPS for row in catalog.get(group, [])
                if (relative := normalize_image(row.get('image')))}

    def cache_images(self, catalog: dict) -> dict:
        """把目录里的图标下载到本地。单个失败只记日志，不影响导入结果。"""
        rels = sorted(self.image_paths(catalog))
        missing = [rel for rel in rels if not (self.media / rel).is_file()]

        def download(relative: str) -> None:
            target = self.media / relative
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                fetch_asset(relative, target)
            except (ImportError, OSError) as exc:
                LOG.warning('图标 %s 下载失败：%s', relative, exc)

        if missing:
            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(download, missing))
        cached = sum(1 for rel in rels if (self.media / rel).is_file())
        return {'total': len(rels), 'cached': cached}

    def media_state(self, snapshot: dict | None) -> dict:
        if not snapshot or 'catalog' not in snapshot:
            return {'total': 0, 'cached': 0}
        rels = sorted(self.image_paths(snapshot['catalog']))
        cached = sum(1 for rel in rels if (self.media / rel).is_file())
        return {'total': len(rels), 'cached': cached}

    def backfill_catalog_images(self, snapshot: dict, mapping: dict) -> tuple[dict | None, bool]:
        patch = snapshot['patch']
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            saved = db.execute(
                "SELECT payload FROM sources WHERE source='maomi' AND route='explorer' AND patch=?",
                (patch,),
            ).fetchone()
            if saved is None:
                return None, False
            current = json.loads(saved[0])
            if current['generation'] != snapshot['generation']:
                return current, False
            changed = False
            for group in MEDIA_GROUPS:
                for row in current['catalog'].get(group, []):
                    found = mapping.get(row['id'])
                    if not row.get('image') and found:
                        row['image'] = found
                        changed = True
            if changed:
                db.execute(
                    "UPDATE sources SET payload=? WHERE source='maomi' AND route='explorer' AND patch=?",
                    (json.dumps(current, ensure_ascii=False), patch),
                )
        return current, changed

    def refresh_images(self) -> dict:
        """读取素材目录，为已有快照补齐图标路径和本地文件。"""
        snapshots = self.sources('maomi')
        patched = 0
        if snapshots:
            with TemporaryDirectory(dir=self.root) as directory:
                directory = Path(directory)
                assets, static = directory / 'assets.json', directory / 'static.js'
                fetch_maomi('catalog', assets)
                fetch_maomi('static', static)
                mapping = image_map(json.loads(assets.read_text(encoding='utf-8-sig')),
                                    parse_assignment(static, '__TFT_S18_STATIC__'))
            for snapshot in snapshots:
                current, changed = self.backfill_catalog_images(snapshot, mapping)
                patched += changed
                if current:
                    self.cache_images(current['catalog'])
        return {'snapshots': len(snapshots), 'patched': patched, 'media': self.media_state(self.maomi())}

    def sync_maomi(self) -> dict:
        with TemporaryDirectory(dir=self.root) as directory:
            directory = Path(directory)
            paths = {}
            for key, name in LOCAL_NAMES.items():
                path = directory / name
                try:
                    fetch_maomi(key, path)
                except (OSError, ImportError):
                    if key in ('overview', 'ratings'):
                        continue
                    raise
                paths[key] = path
            snapshot = self.import_maomi(paths)
        self.prune_snapshots()
        return snapshot

    def prune_snapshots(self):
        current = {row['generation'] for row in self.sources('maomi')}
        for folder in self.snapshots.iterdir():
            if re.fullmatch('[a-fA-F0-9]{12,128}', folder.name) and folder.name not in current:
                # 保留刚替换的快照一段时间，供已有查询完成。
                if folder.stat().st_mtime < datetime.now().timestamp() - 86400:
                    parquet = folder / 'boards.parquet'
                    parquet.unlink(missing_ok=True)
                    if not any(folder.iterdir()):
                        folder.rmdir()

    def saved(self, patch: str):
        with self.db() as db:
            return [{'id': key, 'name': name, 'units': json.loads(units)} for key, name, units in
                    db.execute('SELECT id, name, units FROM saved_boards WHERE patch=? ORDER BY id DESC', (patch,))]

    def save_board(self, patch: str, name: str, units: list):
        with self.db() as db:
            cursor = db.execute('INSERT INTO saved_boards (patch, name, units, saved_at) VALUES (?, ?, ?, ?)',
                                (patch, name, json.dumps(units), utc_now()))
            return {'id': cursor.lastrowid, 'name': name, 'units': units}

    def delete_board(self, board_id: int):
        with self.db() as db:
            db.execute('DELETE FROM saved_boards WHERE id=?', (board_id,))
