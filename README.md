# 云顶阵容研究室

个人使用的端游《云顶之弈》阵容分析工具，可部署到飞牛 fnOS。网页提供阵容推荐、转职携带者和终局样本对比、锁定棋子的变阵分析、海克斯图鉴，以及个人阵容收藏。

## 部署到飞牛 fnOS

1. 把项目源码放进飞牛的一个目录，确保 Docker 能访问它。复制 `.env.example` 为 `.env`，本机使用默认端口 8787。
2. 在项目目录下新建 `data`，或把 `TFT_HOST_DATA` 改为一个已有的绝对路径。确保配置中的 `TFT_UID`、`TFT_GID` 可以写入该目录。默认使用 UID/GID 1000，可用飞牛终端的 `id` 查看当前账号。
3. 在该目录执行以下命令，也可在飞牛 Docker 的 Compose 项目中导入本目录的 `compose.yaml` 和源码。

```bash
mkdir -p data
docker compose up -d --build
docker compose ps
```

4. 用局域网内的电脑或手机打开 `http://NAS_IP:8787`，进入「数据管理」，导入猫咪 TFT 快照和 TFTable 页面。

构建镜像时需要访问 Node、Python 镜像和包仓库。服务运行后，打开页面和查询只读本地快照。默认端口面向局域网，应用按单人自用设计，没有独立登录。

更新源码后再次运行 `docker compose up -d --build`。备份时先停止应用，再复制 `data`，其中保存 SQLite 收藏和 Parquet 快照。

## 导入数据

- **猫咪 TFT**：点击「导入猫咪 TFT」取得公开的 S18 对局、装备、羁绊及赛季资料。只有三份对局文件的批次号、源校验值和记录数一致时才发布。更新失败会保留已导入快照。默认手动导入，可在允许的情况下配置 `TFT_SYNC_HOURS` 自动更新。
- **TFTable**：分别打开 [阵容](https://tftable.cc/comps)、[趋势](https://tftable.cc/trends)或[装备](https://tftable.cc/items)，保存完整 HTML 后在「数据管理」上传。装备页未声明版本时可手动填写，也可先导入同一发布时间的阵容或趋势页来匹配。项目使用本地导入方式，TFTable 的自动采集授权由站方决定。 [TFTable 使用条款](https://tftable.cc/terms)
- **离线导入猫咪 TFT**：将 `explorer_records.json.gz`、`explorer_record_items.json.gz`、`explorer_record_traits.json.gz`、`analytics_entities.json`、`tft_s18_data.js` 放在同一目录。可附加 `overview_boot_current.js` 和 `augment_ratings.json`。

```bash
python -m backend.app import-maomi /path/to/snapshot
```

目前猫咪对局解析支持 S18 v7/v8 格式。两个来源的区服覆盖未确认，原样展示为参考，正式服和测试服按各自版本显示。两站样本口径独立，仓库不包含站点数据。国服个人战绩未接入。

海克斯图鉴会显示来源提供的公开评分。没有评分的版本显示强化效果，以及说明文字中明确涉及且阵容包含的羁绊。转职和变阵的羁绊变化由静态规则推演，特殊羁绊以客户端显示为准。终局样本用于比较观察结果，无法重现每回合阵容。

## 本地开发

运行需要 Python 3.13、Node.js 24。可在 Windows PowerShell 中从源码目录构建并启动。

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
npm.cmd --prefix web ci
npm.cmd --prefix web run build
& .\.venv\Scripts\python.exe -m backend.app serve
```

访问 `http://127.0.0.1:8787`。需要前端热更新时保留后端进程，并另外运行 `npm --prefix web run dev`。

测试：安装 `pytest==8.4.2`、`httpx==0.28.1` 后在仓库根目录运行 `python -m pytest -q`。GitHub Actions 会运行后端测试、前端构建和镜像构建。运行数据、快照、依赖和 `.env` 已从 Git 跟踪范围排除。
