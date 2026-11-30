import logging
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .analysis import RANK_NAMES, active_traits, emblem_options, observed_variants, trait_changes
from .sources import IMAGE_TYPES, ImportError, id_key, normalize_image, parse_tftable
from .storage import Store, utc_now

LOG = logging.getLogger('tft-planner')
DEFAULT_WEB = Path(__file__).resolve().parents[2] / 'web' / 'dist'
MAX_UPLOAD_BYTES = 4 * 1024 * 1024


class BoardSelection(BaseModel):
    patch: str = ''
    units: list[str] = Field(max_length=12)
    locked: list[str] = Field(default_factory=list, max_length=10)
    level: int = Field(default=8, ge=1, le=12)
    rank: int = Field(default=-1, ge=-1, le=6)
    minimum: int = Field(default=10, ge=1, le=10000)
    emblem: str | None = None
    carrier: str | None = None
    required_trait: str = ''
    trait_level: int = Field(default=0, ge=0, le=16)


class SavedBoard(BaseModel):
    patch: str
    name: str = Field(min_length=1, max_length=80)
    units: list[str] = Field(min_length=1, max_length=12)


def public_metadata(snapshot):
    return {key: value for key, value in snapshot.items() if key != 'catalog'}


def create_app(root: Path | None = None, web_root: Path | None = None):
    store = Store(root or Path(os.getenv('TFT_DATA_DIR', 'data')))
    web_root = web_root or Path(os.getenv('TFT_WEB_DIR', str(DEFAULT_WEB)))
    gate = Lock()
    shutdown = Event()
    sync = {'state': 'idle', 'message': '', 'finished_at': None}
    interval = int(os.getenv('TFT_SYNC_HOURS', '0'))

    def run_sync():
        try:
            result = store.sync_maomi()
            sync.update(state='ready', message=f"已更新 {result['patch']} 快照", finished_at=utc_now())
        except Exception as exc:
            LOG.exception('猫咪 TFT 更新失败')
            reason = str(exc) if isinstance(exc, ImportError) else '请查看容器日志后重试'
            sync.update(state='error', message=f'更新失败，{reason}。已有快照仍可查询。', finished_at=utc_now())
        finally:
            gate.release()

    def start_sync():
        if not gate.acquire(blocking=False):
            return False
        sync.update(state='running', message='正在导入猫咪 TFT 快照')
        Thread(target=run_sync, daemon=True).start()
        return True

    def schedule():
        while not shutdown.wait(max(1, interval) * 3600):
            start_sync()

    @asynccontextmanager
    async def lifespan(_app):
        shutdown.clear()
        if interval > 0:
            Thread(target=schedule, daemon=True).start()
        yield
        shutdown.set()

    app = FastAPI(title='云顶阵容研究室', lifespan=lifespan)

    def snapshot_for(patch):
        snapshot = store.maomi(patch)
        if not snapshot:
            raise HTTPException(404, '这个补丁还没有猫咪 TFT 快照，请先导入。')
        return snapshot

    def validate_ids(catalog, ids):
        known = {row['id'] for row in catalog['units']}
        if len(set(ids)) != len(ids) or any(value not in known for value in ids):
            raise HTTPException(422, '阵容包含重复或未知棋子。')

    def valid_rank(snapshot, rank):
        if rank == -1:
            return 0
        if rank not in snapshot['rank_groups']:
            raise HTTPException(422, '快照没有该段位样本。')
        return 1 << rank

    @app.get('/api/health')
    def health():
        return {'ok': True}

    @app.get('/api/state')
    def state(patch: str = ''):
        snapshots = store.sources('maomi')
        active = next((row for row in snapshots if row['patch'] == patch), None) if patch else None
        active = active or (snapshots[0] if snapshots else None)
        if active:
            active = {**active, 'ranks': [{'id': k, 'name': v} for k, v in RANK_NAMES.items()
                                          if k in active['rank_groups']]}
        return {'maomi': active, 'patches': [public_metadata(s) for s in snapshots],
                'tftable': store.sources('tftable'), 'sync': dict(sync),
                'media': store.media_state(active),
                'saved': store.saved(active['patch']) if active else []}

    @app.post('/api/sync/maomi', status_code=202)
    def sync_maomi():
        start_sync()
        return dict(sync)

    @app.post('/api/media/refresh')
    def refresh_media():
        try:
            return store.refresh_images()
        except ValueError as exc:
            raise HTTPException(502, '无法读取图标清单，请稍后重试。') from exc
        except OSError as exc:
            raise HTTPException(502, '无法获取图标清单，请检查网络后重试。') from exc

    @app.post('/api/import/tftable')
    def import_tftable(file: Annotated[UploadFile, File()],
                       patch: Annotated[str, Form(max_length=32)] = ''):
        content = file.file.read(MAX_UPLOAD_BYTES + 1)
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, '文件超过 4 MB。')
        patch = patch.strip()
        if patch and not re.fullmatch(r'[0-9][a-zA-Z0-9.\-]{1,31}', patch):
            raise HTTPException(422, '补丁格式无效，例如 18.7 或 19.pbe.1126。')
        try:
            result = parse_tftable(content.decode('utf-8-sig'), patch)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise HTTPException(422, str(exc) if isinstance(exc, ImportError) else '无法识别 TFTable 网页数据。') from exc
        if not result['patch'] and result['generated_at']:
            families = {entry['patch'] for entry in store.sources('tftable')
                        if entry['generated_at'] == result['generated_at'] and entry['patch']}
            if len(families) == 1:
                result['patch'] = families.pop()
                result['environment'] = 'pbe' if 'pbe' in result['patch'].lower() else 'live'
        result.update(source='tftable', region='unknown', imported_at=utc_now())
        store.publish('tftable', result['route'], result['patch'], result)
        return result

    @app.get('/api/emblems/{emblem_id}')
    def get_emblem(emblem_id: str, patch: str = '', level: int = Query(0, ge=0, le=12),
                   rank: int = Query(-1, ge=-1, le=6), minimum: int = Query(20, ge=1, le=10000),
                   locked: Annotated[list[str] | None, Query(max_length=10)] = None):
        snapshot = snapshot_for(patch)
        catalog = snapshot['catalog']
        emblem = next((row for row in catalog['emblems'] if row['id'] == emblem_id), None)
        if emblem is None:
            raise HTTPException(404, '此版本未收录该转职。')
        validate_ids(catalog, locked or [])
        options = emblem_options(store.active_board_file(snapshot), snapshot['patch'], emblem_id,
                                 level, valid_rank(snapshot, rank), locked or [], minimum)
        for row in options:
            before = active_traits(catalog, row['example'])
            after = active_traits(catalog, row['example'], emblem['trait'], row['holder'])
            row['trait_changes'] = trait_changes(catalog, before, after)
        refs = []
        for entry in store.sources('tftable'):
            for item in entry['emblems']:
                if id_key(item['id']) == id_key(emblem_id):
                    refs.append({'patch': entry['patch'], 'environment': entry['environment'], **item})
        return {'emblem': emblem, 'results': options, 'tftable': refs, 'meta': public_metadata(snapshot)}

    @app.post('/api/variants')
    def variants(body: BoardSelection):
        snapshot = snapshot_for(body.patch)
        catalog = snapshot['catalog']
        if not body.units or not set(body.locked) <= set(body.units):
            raise HTTPException(422, '请选择原阵容，锁定棋子必须在原阵容中。')
        validate_ids(catalog, body.units)
        validate_ids(catalog, body.locked)
        emblem = next((row for row in catalog['emblems'] if row['id'] == body.emblem), None)
        if body.emblem and (not emblem or body.carrier not in body.units):
            raise HTTPException(422, '请选择此版本的转职和原阵容中的携带者。')
        trait = emblem['trait'] if emblem else None
        if body.required_trait and not any(row['id'] == body.required_trait and
                                           body.trait_level in row['breakpoints'] for row in catalog['traits']):
            raise HTTPException(422, '请选择该羁绊的有效档位。')
        original = active_traits(catalog, body.units, trait, body.carrier)
        required = list(dict.fromkeys(body.locked + ([body.carrier] if body.carrier and emblem else [])))
        results = observed_variants(store.active_board_file(snapshot), snapshot['patch'], body.units,
                                    required, body.level, valid_rank(snapshot, body.rank), body.minimum,
                                    body.emblem or '', body.carrier or '', body.required_trait, body.trait_level)
        for board in results:
            board['trait_changes'] = trait_changes(catalog, original, active_traits(catalog, board['units'], trait, body.carrier))
        return {'results': results, 'meta': public_metadata(snapshot), 'emblem_stats_applied': bool(emblem)}

    @app.post('/api/saved', status_code=201)
    def save_board(body: SavedBoard):
        snapshot = snapshot_for(body.patch)
        validate_ids(snapshot['catalog'], body.units)
        if not body.name.strip():
            raise HTTPException(422, '阵容名称不能为空。')
        return store.save_board(body.patch, body.name.strip(), body.units)

    @app.delete('/api/saved/{board_id}', status_code=204)
    def delete(board_id: int):
        store.delete_board(board_id)

    @app.get('/media/{asset:path}', include_in_schema=False)
    def media(asset: str):
        if normalize_image(asset) != asset:
            raise HTTPException(404, '图标不存在。')
        target = (store.media / asset).resolve()
        media_type = IMAGE_TYPES.get(target.suffix.lower())
        if media_type is None or not target.is_relative_to(store.media.resolve()) or not target.is_file():
            raise HTTPException(404, '图标不存在。')
        headers = {'Cache-Control': 'public, max-age=31536000, immutable', 'X-Content-Type-Options': 'nosniff'}
        if media_type == 'image/svg+xml':
            headers['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
        return FileResponse(target, media_type=media_type, headers=headers)

    if (web_root / 'assets').is_dir():
        app.mount('/assets', StaticFiles(directory=web_root / 'assets'), name='assets')

    @app.get('/', include_in_schema=False)
    def index():
        if not (web_root / 'index.html').is_file():
            raise HTTPException(503, '前端尚未构建，请先在 web 目录运行 npm run build。')
        return FileResponse(web_root / 'index.html')

    return app
