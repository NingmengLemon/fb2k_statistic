# fb2k statistic

基于 [beefweb](https://github.com/hyperblast/beefweb) 插件的 foobar2000 播放统计器。订阅播放器状态流，把连续收听拆成片段记录到 SQLite。

## 特性

- 以文件路径为首选标识，已知路径优先，路径缺失时回退到元数据，改标签不会把历史拆散
- 每段记录开始时间、收听秒数、起止位置与结束原因
- 片段保存播放当时的元数据快照，重打标签不会改写历史；快照带完成度与 seek 标记
- `identity` 命令可以查重复曲目、批量改路径前缀、合并曲目并重挂片段
- 可选直读曲库标签，补齐缺字段并校准播放元数据；`library check` 对比记录与文件
- 可选的本地 Chromaprint 指纹扫描，按相同指纹列出重复曲目，全程不联网
- 正在播放的片段每 30 秒写入会话日志，硬杀或断电后重启会恢复为 `recovered` 片段
- 断线自动重连，指数退避；控制台 Ctrl+C 或 `stop` 命令会先落盘再退出
- `status` 查看运行状态与今日播放量，`doctor` 依次检查配置、日志、数据库与 beefweb
- 旧版 `fb2k_statistic` 数据库可迁移，旧 ID 保留为可追溯的标识
- 配置严格校验，未知键直接报错，凭据不会出现在日志与 `config show` 中

路线图与后续设计见 [docs/roadmap.md](docs/roadmap.md)，独立的年度听歌报告生成器见 [packages/annual-report](packages/annual-report/README.md)。

## 要求

- Python 3.12 及以上
- [uv](https://docs.astral.sh/uv/)
- foobar2000 与 beefweb 插件（beefweb 默认监听 `127.0.0.1:8880`）

## 安装

```powershell
uv sync
```

## 配置

```powershell
Copy-Item config.example.json config.json
```

然后在 `config.json` 填入 beefweb 的地址与凭据。

| 键 | 默认值 | 说明 |
| --- | --- | --- |
| `api_root` | `http://127.0.0.1:8880/api` | beefweb API 根地址 |
| `username` / `password` | 空 | HTTP Basic 凭据，可留空 |
| `database_path` | `fb2k_playback_statistic.db` | SQLite 数据库文件路径，相对路径按配置文件所在目录解析 |
| `artist_delimiters` | `["/", ","]` | 多艺人字段的分隔符 |
| `preserved_artists` | `["Leo/need"]` | 名字里含分隔符、不应被拆开的艺人 |
| `artist_join` | `"|"` | 数据库中多艺人的连接符 |
| `record_threshold` | `0.0` | 小于该秒数的片段不写库 |
| `library_roots` | `[]` | 允许直读的目录白名单，空表示不限制 |
| `library_timeout` | `2.0` | 单次读标签的超时秒数 |
| `fpcalc_path` | `fpcalc` | `fpcalc` 可执行文件，可写绝对路径 |
| `fingerprint_length` | `120` | 指纹分析的前 N 秒，改变它等于换算法 |
| `fingerprint_timeout` | `30.0` | 单次指纹计算的超时秒数 |
| `backup_keep` | `7` | 保留的备份份数，迁移前自动备份也用它 |
| `checkpoint_interval` | `30.0` | 会话日志的刷新间隔，决定进程被杀或断电时最多丢多少秒 |
| `heartbeat_interval` | `30.0` | 心跳文件刷新间隔，`status` 据此判断进程是否在跑 |
| `retry_interval` / `max_retry_interval` | `2.0` / `60.0` | 重连退避 |
| `request_timeout` | `10.0` | 单次请求超时 |
| `log_level` / `log_file` | `INFO` / 空（示例为 `fb2kstat.log`） | 日志设置，相对路径按配置文件目录解析 |
| `log_max_bytes` / `log_backup_count` | `5000000` / `3` | 日志按大小轮转 |

优先级从高到低：命令行参数、环境变量（`FB2K_` 前缀）、`.env`、`config.json`。例如 `FB2K_LOG_LEVEL=DEBUG` 可以临时打开调试日志。`.env` 只放 `FB2K_` 开头的变量，未知键会直接报错，不要与其它项目共用。

旧版的 `fb2k_artist_delimiters` 与 `database_artist_delimiter` 仍被接受。`columns_as_id` 必须从旧配置里删掉，它不再有含义；`record_threshold` 现在会真正过滤过短的片段。

## 使用

```powershell
uv run fb2k-statistic run
```

其他命令：

```powershell
uv run fb2k-statistic inspect                    # 打印当前曲目与解析结果，不写库
uv run fb2k-statistic status                     # 运行状态、今日片段、最近错误或警告
uv run fb2k-statistic status --json              # 同样的内容，供脚本消费
uv run fb2k-statistic doctor                     # 检查配置、日志、数据库与 beefweb
uv run fb2k-statistic doctor --json
uv run fb2k-statistic identity conflicts         # 重复曲目、非规范路径、路径碰撞
uv run fb2k-statistic identity relocate --old D:/Music --new E:/Music --dry-run
uv run fb2k-statistic identity merge <source> <target> --dry-run
uv run fb2k-statistic identity backfill --library-root D:/Music --dry-run
uv run fb2k-statistic library check              # 对比记录与文件标签，默认抽查 200 条
uv run fb2k-statistic fingerprint scan --limit 50
uv run fb2k-statistic fingerprint duplicates --json
uv run fb2k-statistic export --since 2026-01-01 --output plays.jsonl
uv run fb2k-statistic backup create --keep 7
uv run fb2k-statistic db check
uv run fb2k-statistic config init --config config.json
uv run fb2k-statistic config check
uv run fb2k-statistic config show                # 打印生效配置，凭据打码
uv run fb2k-statistic stop                       # 通知正在运行的采集器落盘退出
uv run fb2k-statistic db upgrade                 # 应用结构迁移
uv run fb2k-statistic db version
uv run fb2k-statistic run --run-for 30           # 跑 30 秒后退出，用于冒烟测试
```

`status` 读取数据库旁的心跳文件，不探测锁，因此可以随时运行而不干扰正在启动的采集器。心跳超过 90 秒未刷新，或心跳里的进程已不存在，都会显示为 `stale`。它会打印生效的配置文件路径，没有找到配置文件时显示 `built-in defaults`。数据库结构需要升级、属于旧版结构或无法读取时，`status` 以退出码 1 结束。`doctor` 在有检查失败时以退出码 1 结束。同一时间只允许一个采集器使用同一个数据库，第二个实例会直接报错退出。`stop` 会在数据库旁写一个 `.stop` 文件，采集器最多几秒内检测到并正常收尾。

## 标识维护

```powershell
uv run fb2k-statistic identity conflicts
uv run fb2k-statistic identity relocate --old D:/Music --new E:/Music --dry-run
uv run fb2k-statistic identity merge <source> <target> --dry-run
uv run fb2k-statistic identity backfill --library-root D:/Music --dry-run
```

- `conflicts` 列出当前元数据相同的多条曲目、未规范化的路径身份、规范化后落到同一路径的身份，以及没有任何身份的曲目。存在条目时退出码为 1。
- `relocate` 按规范化后的前缀批量改写路径身份，顺带修掉反斜杠或大小写不规范的旧值。目标路径已经属于另一条曲目时整体中止，不会部分写入。
- `merge` 把 source 的全部片段、会话、身份与指纹移到 target，target 保留自己的标题与艺人，专辑和长度只在 target 为空时用 source 补齐。同一算法两边都有指纹时只保留目标行，报告会给出迁移与丢弃数量。两个参数都可以是 32 位曲目 ID，或库里已有的精确路径。
- `backfill` 只读扫描 `--library-root`（或配置中的 `library_roots`）下的音频标签，按与采集器一致的艺人拆分与规范化规则，为尚未绑定路径的历史曲目回填 `kind=path` 身份，并补齐缺失的专辑与曲长；多候选无法通过专辑消歧、多条未绑定曲目争抢同一文件或路径已属他曲时自动跳过，加 `--strict` 在出现不可读文件或歧义条目时以退出码 1 结束。
- `relocate`、`merge` 与 `backfill`（写入模式）会先拿数据库锁，采集器在跑时会直接报错；写入都在单事务里完成并核对行数，对不上即回滚。
- 四个命令都支持 `--json`，`relocate`、`merge` 与 `backfill` 另外支持 `--dry-run`。数据库不存在或未初始化时直接报错，不会顺手建一个新库。

## 曲库直读

直读是可选功能，默认不装 tinytag 也能正常采集：

```powershell
uv sync --extra library
```

安装后，采集器在新曲目开始播放时读一次本地文件标签：

- 文件里有值的字段优先，文件里为空的保留 beefweb 的值；标题两边都为空时用文件名 stem 兜底
- 读取失败、超时、不是本地路径或不在 `library_roots` 内时，整段播放都沿用 beefweb 的元数据，不会重试拖慢状态流
- 读取在后台线程执行，默认 2 秒超时；结果按 `(路径, mtime, 大小)` 缓存，同一段播放只读一次
- 片段记录 `metadata_source`（`fb2k` 或 `file`）与 `metadata_mismatch`（两边都有值但不同的字段名）

`library check` 只读已知路径，对比 `tracks` 里的当前元数据与文件标签：

```powershell
uv run fb2k-statistic library check --limit 50
uv run fb2k-statistic library check --all --json
```

它会分别列出文件不存在、文件不可读、文件没有可用标签、以及字段不一致的条目，有任一问题时退出码为 1。如果该曲目已有指纹扫描记录，还会比较文件当前的 mtime、大小与扫描时的路径，报告被替换、重编码或移动但标签未变的文件。

## 导出契约

推荐项目等下游消费方不必直接读库，用 `export` 拿固定字段：

```powershell
uv run fb2k-statistic export --since 2026-01-01 --output plays.jsonl
uv run fb2k-statistic export --since 2026-10-01 --until 2026-11-01 --format json
```

默认按时间顺序输出 JSONL，一行一条；`--format json` 输出数组。`--since` 含起点，`--until` 不含终点，只写日期时按 UTC 零点处理。数据库需要是结构版本 3 或更高，旧库先跑 `db upgrade`。

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `segment_id` | string | 片段 ID，稳定且唯一 |
| `track_id` | string | 曲目 ID |
| `played_at` | string | 片段开始时间，UTC，ISO 8601 带 `Z` |
| `listened_seconds` | number | 收听秒数，保留 3 位小数 |
| `completion` | number 或 null | 收听比例 0 到 1，保留 6 位；长度未知时为 null |
| `seeked` | boolean | 从非零位置开始或片段内跳转 |
| `title` | string | 播放当时的标题，缺失时回退到当前曲目 |
| `artists` | array | 播放当时的艺人列表 |
| `album` | string 或 null | 播放当时的专辑 |
| `source` | string | 片段来源，如 `collector`、`legacy`、`recovered` |
| `schema_version` | number | 导出时的数据库结构版本 |

字段值优先取片段里的播放快照，旧片段没有快照时回退到当前曲目元数据。导出是流式只读查询，采集器运行时也可以执行。

## 本地指纹

Chromaprint 的 `fpcalc` 需要单独安装并放进 PATH，或用 `fpcalc_path` 指向它：

```powershell
uv run fb2k-statistic fingerprint scan --limit 50
uv run fb2k-statistic fingerprint scan --since 2026-10-01
uv run fb2k-statistic fingerprint duplicates --json
```

- 默认只分析文件前 120 秒，`fingerprint_length` 可改；改变长度等于换一种算法，旧指纹不会被误用
- 每个曲目和算法只存一行，文件 mtime 与大小都没变时跳过；`--force` 强制重扫
- 每 20 条提交一次，中断后重跑会从断点继续；失败的路径进入报告，不中断整批，`--strict` 让有失败时退出码非 0
- `duplicates` 只列指纹完全相同、时长差在容差内的组，合并仍要人工执行 `identity merge`
- 只做精确匹配，不做近似匹配；全程调用本地 `fpcalc`，不发起网络请求

## 运维

```powershell
uv run fb2k-statistic backup create
uv run fb2k-statistic db check
uv run fb2k-statistic config init
```

- `backup create` 用 SQLite 在线备份 API 写一致性快照，默认放在数据库旁的 `backups/`，文件名带 UTC 时间戳；写完后跑 `integrity_check` 并确认表结构，失败会删掉半成品
- `backup_keep` 控制保留份数，默认 7；采集器启动或 `db upgrade` 发现结构版本落后时，会先自动备份再迁移，备份失败则中止迁移
- `db check` 跑 `integrity_check` 与 `foreign_key_check`，有问题时退出码为 1；`--json` 输出机器可读结果
- `config init` 写一份带默认值的配置，已存在时拒绝覆盖，`--force` 才覆盖；写完会重新加载一次，确认不是写了个加载不了的文件。`config check` 只验证当前配置能否加载。
- 采集器启动时在日志里打印横幅：版本、配置路径、数据库路径、API 根，不打印凭据

## 开机自启

[`start.cmd`](start.cmd) 是自启入口。把它的快捷方式放进启动文件夹（`shell:startup`）即可。

脚本用虚拟环境里的 `pythonw.exe` 启动，cmd 窗口会闪一下，之后不再有窗口。手动验证时可以带参数：

```powershell
.\start.cmd --run-for 15
```

日志写到 `fb2kstat.log`，默认按 5 MB 轮转、保留 3 份。虚拟环境或 `config.json` 不存在时，脚本会把原因写进 `startup-error.log` 并退出，不会挂住窗口。pythonw 没有控制台，配置错误也会由启动阶段的日志兜底写进同一份日志。

## 数据模型

```
tracks(id, title, artists, album, length_seconds, created_at, updated_at)
track_identities(track_id, kind, value)   # kind: path / metadata / legacy
play_segments(track_id, started_at, listened_seconds, start_position,
              end_position, end_reason, source, title_at_play,
              artists_at_play, album_at_play, length_at_play, path_at_play,
              completion, seeked, metadata_source, metadata_mismatch,
              playlist_id, playlist_index, playlist_item_index, playback_mode,
              created_at)
play_sessions(id, track_id, started_at, start_position, listened_seconds,
              last_position, last_seen, title_at_play, artists_at_play,
              album_at_play, length_at_play, path_at_play, seeked,
              metadata_source, metadata_mismatch, playlist_id, playlist_index,
              playlist_item_index, playback_mode, created_at)
track_fingerprints(track_id, algorithm, fingerprint, duration_seconds, path,
                   file_mtime_ns, file_size, created_at)
```

- `kind=path` 是首选标识，值经过反斜杠折叠、大小写归一；已知路径永远不会被冲突的元数据顶掉
- `kind=metadata` 是标题与艺人集合的规范化 JSON，用于流媒体与未知路径的回退
- `kind=legacy` 保存旧库的 `music_id`，只用于追溯，不参与新播放的匹配
- `*_at_play` 是播放当时的元数据快照，只增不改；`artists_at_play` 存 JSON 数组，文件标签与播放器值使用同一套艺人拆分规则，`completion` 是收听秒数除以片段长度并截断到 0 到 1，`seeked` 表示从非零位置开始或在片段内检测到位置跳变
- `metadata_source` 是快照来源（`fb2k` 或 `file`），`metadata_mismatch` 是文件标签与播放器值都有但不一致的字段名列表

`play_sessions` 是进行中片段的会话日志，每条播放记录一行，正常结束时与对应的 `play_segments` 行在同一事务里切换。它不保存历史，只保存当前这一段；启动时遗留的行会转成 `recovered` 片段。

片段在自然播完（`finished`）、单曲循环回绕（`repeat`）、手动切歌（`switch`）、暂停（`pause`）、停止（`stop`）、休眠中断（`suspend`）、断线（`disconnect`）与进程退出（`shutdown`）时结束。暂停会切分成两段，合并会话是下游分析的事，原始观测保持原样。退出前会再请求一次播放器状态，避免终点位置停留在最后一条推送的时刻。

已知路径优先意味着：两首同名同艺人的文件如果路径不同、且第二个路径尚未见过，会通过元数据回退合并到同一条曲目；但一旦某个路径已经绑定到某条曲目，改标签不会把它改判到别的曲目。

pythonw 下 `taskkill` 或断电不会执行收尾，但会话日志会留下最后一段：重启后它被转成 `end_reason=recovered` 的片段，损失不超过 `checkpoint_interval`。恢复在单实例锁内执行，因此启动时看到的会话行必然来自已经退出的进程；采集器在跑的时候，`status` 会把这一行显示为 `current`，否则显示为 `interrupted`。正常停止仍建议用 `stop` 命令，这样终点位置会再刷新一次。

曲目元数据只在字段非空时更新，删除标签里的专辑不会清空已存专辑。

## 从旧版迁移

迁移会重建曲目标识，把 title 与艺人集合相同的旧条目合并，并保留旧 ID。先备份数据库，再执行：

```powershell
uv run fb2k-statistic migrate-legacy `
  --source fb2k_playback_statistic.legacy-20261023.db `
  --report migration-report.json
```

目标库已有数据时会拒绝执行，确认要覆盖时加 `--force`。迁移在一个事务里完成，提交前会逐条核对片段 ID、曲目映射、时间戳、收听秒数与首尾时间，任何一项对不上都会回滚并报错退出。

旧版的 `musicitem.duration` 实际是首次收听的时长而不是曲目长度，迁移不会沿用；曲目长度在下一次播放该曲目时由 beefweb 补齐。

## 开发

```powershell
uv run ruff check src tests
uv run ruff format --check src tests
uv run ty check
uv run pytest
```

本地开发用 `uv sync --all-groups --all-extras` 安装测试所需的可选依赖，CI 也按同样的方式同步。

数据库结构版本记录在 `schema_version` 表，迁移列表在 `src/fb2k_statistic/db/migrations.py`。

`tests/fake_beefweb.py` 是一个可编排的假 beefweb 服务，`tests/test_e2e.py` 用它驱动真实的采集循环，覆盖播放、暂停、切歌、断流重连、退避与停止，不需要启动 foobar2000。需要对照协议时可以把 beefweb 源码克隆到 `.reference/beefweb`，该目录已被忽略。

## 说明

- 时间统一存为 UTC 的无时区 datetime，SQLite 不保留时区信息
- SQLite 开启 WAL、外键、FULL 同步与 5 秒忙等待，既允许采集器写入时其他进程只读，也让已提交的检查点在断电后仍然存在
- 锁、停止文件与心跳文件都放在数据库旁边，后缀分别是 `.lock`、`.stop`、`.heartbeat`
- 本程序只读 beefweb，不修改 foobar2000 的任何配置
- `config.json`、数据库、`backups/` 与 `.reference/` 都在 `.gitignore` 内
