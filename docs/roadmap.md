# 路线图

本页记录当前状态、优先级与设计判断。完成的事项从待办移到现状，不保留操作过程。

## 现状

- 版本 0.8.0，数据库结构版本 4，215 个测试，CI 覆盖 Ubuntu 与 Windows
- 数据规模：10,614 条曲目、44,811 条片段、约 2,271 小时
- 标识模型：路径优先，元数据回退，旧库 ID 作为追溯别名
- 运行方式：pythonw 自启，文件日志轮转，单实例锁，`stop` 文件停止
- 崩溃恢复：进行中的片段写入 `play_sessions` 会话日志，打开时立刻写，之后每 30 秒刷新；重启时在单实例锁内把遗留记录转成 `end_reason=recovered` 的片段，片段 ID 复用会话 ID 以保证幂等
- 片段快照：`play_segments` 与 `play_sessions` 保存播放当时的标题、艺人、专辑、长度、路径，以及 `completion` 与 `seeked`；重打标签不改写历史
- 标识维护：`identity conflicts` 列出重复曲目与路径碰撞，`identity relocate` 批量改路径前缀，`identity merge` 合并曲目并重挂片段、会话与身份；写操作在数据库锁内完成，提交前核对行数
- 运行状态：`status` 读心跳文件与数据库，不探测锁，报告进程状态、今日片段、当前或中断的曲目与最近一条错误或警告；`doctor` 检查配置、日志、数据库可写与 beefweb 认证，两者都支持 `--json`
- 端到端测试：aiohttp 假 beefweb 覆盖播放、暂停、切歌、断流重连、退避与停止，不需要启动 foobar2000
- 曲库直读：`library` extra 用 tinytag 在开播时读文件标签，文件值优先、空值保留播放器值，并记录 `metadata_source` 与 `metadata_mismatch`；`library check` 对比记录与文件
- 导出契约：`export` 输出固定字段的 JSONL 或 JSON，优先使用播放快照、旧片段回退到当前元数据，支持 `--since`、`--until` 与 `schema_version`
- 已知缺口：没有音频指纹

## 优先级

| 编号 | 事项 | 优先级 | 估计 | 验收标准 |
| --- | --- | --- | --- | --- |
| R8 | 本地 Chromaprint 指纹 | P2 | 1 天起 | 同音频不同标签、不同路径能被聚类，全程不联网 |
| R9 | 运维小项 | P3 | 零碎 | 在线备份、启动横幅、`db check`、`config init` |

## R8 本地 Chromaprint 指纹

这里的“库”指 Python 包或命令行工具，不是指纹数据库。

### 工具链

- Chromaprint 是指纹算法与 C 库，`fpcalc` 是官方命令行工具
- `pyacoustid 1.3.1` 是 Python 封装，默认也是调用 `fpcalc`；直接用子进程更省依赖
- `chromaprint` 这个 PyPI 包是终端配色工具，不是指纹库，别装错
- AcoustID 是可选的在线查询服务，本项目默认不使用

### 本机能做到什么

- `fpcalc.exe` 已在本机 PATH 上
- 实测取前 120 秒：FLAC 约 0.12 秒，MP3 约 0.10 秒，JSON 输出 2.2 到 2.8 KB
- 13k 首全量约 25 到 30 分钟，磁盘占用几十 MB，完全可接受
- 全程本地计算，不发起网络请求

### 能解决与不能解决

能：

- 同一个录音的不同副本（无损复制、不同编码、改过标签、改过路径）聚类
- 文件被替换或重新编码时，识别“同一路径、不同音频”
- 为 `identity merge` 与 `identity relocate` 提供音频层面的证据

不能：

- 在没有 AcoustID 查询的情况下把指纹映射成 MusicBrainz MBID
- 识别短片段或现场版与原版这类差异较大的录音
- 替代标签校正。指纹只回答“是不是同一段音频”，不回答“标题该怎么写”

如果只是想要 MBID，先读标签：样本里 12% 的文件已经带 MusicBrainz ID。剩下的需要在线查询 AcoustID，或者接受没有 MBID，这不在本地指纹的范围里。

### 设计

分两期：

期一，精确匹配。新增 `track_fingerprints` 表，记录曲目、算法、指纹、时长、来源路径、mtime 与计算时间。批处理命令 `fingerprint scan` 支持断点续跑、`--limit`、`--since`，绝不进入播放热路径。先按指纹完全相等与时长接近分组，输出重复组，再由 `identity merge` 处理。

期二，近似匹配。解码指纹为整数序列，在时长窗口内做相似度比较，用于识别重编码副本。这一步才需要处理 Chromaprint 的压缩格式，成本更高，先不做。

全程只调用本地 `fpcalc`，不发起网络请求。指纹本身是标识符，数据库只存本地。

### 验收

- 同一录音的两份文件（不同标签、不同路径）进入同一组
- 移动并改标签后的文件能被重新关联
- 全量扫描可中断、可续跑，失败文件进入报告而不是中断整批
- 不产生任何网络请求

## R9 运维小项

- 在线备份：SQLite backup API 做一致性快照，保留 N 份，迁移前自动备份
- 启动横幅：版本、配置路径、数据库路径、API 根，不打印凭据
- `db check`：`integrity_check` 与 `foreign_key_check`
- 片段记录 `playlist_id` / `playlist_index` 作为会话上下文
- `config init`、`config check`
- pre-commit 与 Dependabot

## 暂不做

- 重新打包 exe。pythonw 已解决窗口问题
- Web UI、多用户、云端同步
- 把 SQLite 换成 PostgreSQL
- 在采集器热路径里做音频分析或指纹计算
- 默认联网查询 AcoustID
- 过度细的指标与告警

## 开放问题

| 编号 | 问题 | 影响 |
| --- | --- | --- |
| Q3 | 指纹只做精确匹配，还是继续做近似匹配 | 期二成本明显更高 |
| Q4 | 是否需要在线 AcoustID 查询，作为显式可选命令 | 与“不联网”的默认立场冲突，需明确开关 |
| Q5 | 重复曲目自动合并还是人工确认 | 影响 `identity merge` 与 R8 的交互 |
| Q6 | 播放列表上下文是否长期保留 | 与推荐侧的会话共现有关，也有隐私顾虑 |
