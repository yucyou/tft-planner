import argparse
import os
from pathlib import Path

from .main import create_app
from .storage import LOCAL_NAMES, Store


def main():
    parser = argparse.ArgumentParser(description='云顶阵容研究室')
    parser.add_argument('--data', type=Path, default=Path(os.getenv('TFT_DATA_DIR', 'data')))
    commands = parser.add_subparsers(dest='command', required=True)
    serve = commands.add_parser('serve')
    serve.add_argument('--host', default='127.0.0.1')
    serve.add_argument('--port', type=int, default=8787)
    commands.add_parser('sync-maomi')
    importer = commands.add_parser('import-maomi')
    importer.add_argument('directory', type=Path)
    args = parser.parse_args()
    if args.command == 'serve':
        import uvicorn

        uvicorn.run(create_app(args.data), host=args.host, port=args.port)
        return
    store = Store(args.data)
    if args.command == 'sync-maomi':
        snapshot = store.sync_maomi()
    else:
        paths = {key: args.directory / filename for key, filename in LOCAL_NAMES.items()
                 if (args.directory / filename).is_file()}
        missing = set(LOCAL_NAMES) - set(paths) - {'ratings', 'overview'}
        if missing:
            parser.error('缺少文件：' + ', '.join(LOCAL_NAMES[k] for k in sorted(missing)))
        snapshot = store.import_maomi(paths)
    print(f"已导入 {snapshot['patch']}，{snapshot['samples']:,} 条玩家样本。")


if __name__ == '__main__':
    main()
