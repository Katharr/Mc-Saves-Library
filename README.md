# Mc-Saves-Library

一个面向个人与小团队的 Minecraft **冷备份** 存档归档库与可视化浏览工具。  
*A local Minecraft cold-backup save archive & gallery with interactive 2D hotspot maps, player roster, vanilla-style inventory/shulker viewer, and one-click web import.*

## 为什么需要 Mc-Saves-Library？

如果你玩 Minecraft 好几年，大概率也被这些问题折磨过：

- **存档散落全盘，名字全是「新的世界」**：桌面、下载目录、PCL2 / HMCL 多个实例里到处塞着备份，`world`、`world2`、`新建世界(1)` 根本分不清谁是谁。
- **记不清什么时候玩的、和谁一起玩的、里面留下了什么**：打开文件夹只能看到一堆 `.mca` 和乱码 UUID，既不知道上次游玩时间，也不知道哪个朋友上过号、背包和潜影盒里留着什么家当。
- **每次确认都要切版本进游戏“开盲盒”**：为了看一眼某个旧档的主基地长什么样、刷沙机还在不在，还得装对应版本启动器、等加载、飞半天找建筑。
- **想整理归档，又怕误改、误删老存档**：把活跃存档和冷备份混在一起容易覆盖；直接删除文件夹又担心手滑把几年回忆删没了。

**Mc-Saves-Library** 就是为了把这些散落的旧世界变成一座 **看得见、搜得到、删不坏** 的本地冷备份博物馆。

## 核心特性

- **🗺️ 导入即可查看的可交互 2D 地图**：自动扫描玩家活动热点区域生成网页瓦片地图（支持主世界、下界与基岩层顶部、末地），标注出生点、主基地、农场、床与玩家位置图钉，缩放漫游一眼认出世界。
- **👥 清晰的玩家列表与玩家库**：自动解析正版 / 离线 UUID 并过滤挂机假人，展示每位玩家的时长、坐标与统计数据；网页手动绑定真名后自动汇入全局**玩家库**。
- **🎒 MC 原版风格背包与 27 格潜影盒**：从原版 `minecraft.jar` 提取 2D 物品与 3D 方块图标，配合官方简体中文译名还原装备栏、背包与末影箱 GUI；点击任意潜影盒即可直接展开 27 格内部物品与附魔信息。
- **📥 网页一键冷备份导入**：直接选择本机文件夹即可批量探测世界并复制入库（源目录严格只读不动），自动编号命名、提示疑似重复冷备份，最新导入默认置顶展示。
- **🔍 多维筛选、在线备注与安全软删除**：支持搜索 + 分类 + 版本 / 模式 / 玩家库组合筛选与多种排序；在线编辑分类与备注，不需要的存档一键移入 `delete/` 目录防止误删。
- **🧩 跨版本只读兼容**：支持 MC 26.2+、1.16–1.21.10 Anvil（`.mca`）及早期 Beta McRegion（`.mcr`），不开游戏即可完整读取版本、模式、时长、种子、图标等全部世界信息。

## 目录结构

```text
Mc-Saves-Library/
├── scripts/
│   ├── build_archive.py    # 归档构建总入口（全量解析、原子写盘、软删除与缓存清理）
│   ├── save_importer.py    # 冷备份网页导入、批量探测、玩家库汇总与异步增量流水线
│   ├── nbt_parser.py       # 跨版本只读存档与玩家 NBT 解析器
│   ├── hotspot_finder.py   # .mca 热点区块扫描与旧版 .mcr 2D 渲染
│   ├── map_renderer.py     # uNmINeD 多簇交互瓦片地图编排与图钉生成
│   ├── icon_extractor.py   # 从 minecraft.jar 提取 2D/3D 物品与方块图标
│   ├── item_catalog.py     # 物品 ID 标准化、附魔与中文译名映射
│   ├── uuid_resolver.py    # UUID -> 玩家昵称解析与假人识别
│   └── server.py           # 本地 HTTP 服务（浏览、导入、配置保存与软删除 API）
├── web/
│   └── template.html       # 单页静态画廊前端模板
├── tests/                  # 导入探测、回滚、玩家库与 HTTP API 单元测试
├── docs/adr/               # 架构决策记录（冷备份仅复制入库等）
├── GLOSSARY.md             # 领域术语表
├── config.example.json     # 通用配置模板（本地复制为 config.json 使用）
└── start.bat               # Windows 一键启动本地画廊服务脚本
```

> 注：`saves/`、`tools/`、`.venv/`、`cache/`、`dist/`、`delete/`、`config.json`、`user_overrides.json` 等运行期与个人本地配置均已通过 `.gitignore` 排除，不会提交到仓库。

## 环境准备

1. **Python 3.12+** 及依赖包：
   ```bash
   pip install nbtlib numpy pillow requests
   ```
   （建议使用项目根目录的 `.venv` 虚拟环境。）

2. **外部工具与原版资源**（需自行准备并放入 `tools/` 目录）：
   - `tools/unmined/.../unmined-cli.exe`：从 [uNmINeD](https://unmined.net/) 下载对应平台的 CLI 版本并解压至 `tools/unmined/`。
   - `tools/assets/minecraft.jar`：对应版本的 Minecraft 原版客户端 JAR，用于提取物品与方块材质图标。
   - `tools/assets/zh_cn.json`：Minecraft 官方简体中文语言文件，用于物品与附魔名称本地化。

3. **配置存档目录（可选）**：
   复制 `config.example.json` 为 `config.json`（不创建时默认读取项目根目录下的 `saves/`），按需将 `saves_dir` 设为你的存档冷备份目录，并配置 `real_player_names`、`offline_name_hints` 与 `uuid_aliases`。

## 快速开始

### 1. 启动本地服务并导入 / 浏览

- **Windows**：直接双击根目录的 `start.bat`，将自动启动本地服务并在浏览器打开 `http://127.0.0.1:8765`。
- **命令行**：
  ```bash
  python scripts/server.py
  ```

启动后点击右上角 **「+ 导入存档」**，选择本机文件夹（压缩包请先解压）即可完成复制入库与全量预览构建；所有分类、备注与玩家别名修改会自动写回 `user_overrides.json`。

### 2. 命令行构建（可选）

仅构建 `config.json` 中 `demo_saves` 指定的示例存档：

```bash
python scripts/build_archive.py
```

构建 `saves_dir` 下的全部存档：

```bash
python scripts/build_archive.py --all
```

常用可选参数：
- `--offline`：禁用在线 UUID 查询（仅使用本地缓存、离线匹配与手动别名）
- `--no-web-map`：跳过 uNmINeD 交互式网页瓦片地图生成，加快命令行构建速度
- `--force-icons`：强制重新从 `minecraft.jar` 提取物品图标

构建完成后会在 `dist/` 目录原子生成 `index.html`、`data.json` 以及 `summary.md`。

## 运行测试

```bash
python -m unittest discover -s tests -v
```

## 致谢与依赖

- [uNmINeD](https://unmined.net/) — 2D 瓦片地图渲染引擎
- [nbtlib](https://github.com/vberlier/nbtlib) — Python NBT 解析库
- [Pillow](https://python-pillow.org/) & [NumPy](https://numpy.org/) — 图像处理与等距方块渲染
