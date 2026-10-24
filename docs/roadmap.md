# 路线图

本页记录当前状态、优先级与设计判断。完成的事项从待办移到现状，不保留操作过程。

## 现状

- 版本 0.10.1，数据库结构版本 5，253 个测试，CI 覆盖 Ubuntu 与 Windows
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
- 本地指纹：`fingerprint scan` 调用本地 `fpcalc`，按曲目与算法保存精确指纹，文件未变时跳过；`fingerprint duplicates` 按时长容差输出重复组，供人工执行 `identity merge`
- 运维：`backup create` 用在线备份 API 写一致性快照并按 `backup_keep` 保留，迁移前自动备份；`db check` 校验完整性与外键；`config init/check`；采集器启动日志的横幅不含凭据
- 已知缺口：近似指纹匹配未实现；播放列表上下文尚未记录

## 优先级

| 编号 | 事项 | 优先级 | 估计 | 验收标准 |
| --- | --- | --- | --- | --- |
| R10 | 播放列表上下文 | P3 | 零碎 | 片段能回答来自哪个播放列表的哪一项 |

## R10 播放列表上下文

beefweb 的 `activeItem` 已带 `playlistId` 与 `playlistIndex`。在 `play_segments` 与 `play_sessions` 记录这两个值，随快照写入并在恢复时保留，供推荐侧的会话共现分析；导出契约暂不增加字段。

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
| Q5 | 重复曲目自动合并还是人工确认 | 影响 `identity merge` 与指纹分组的交互 |
| Q6 | 播放列表上下文是否长期保留 | 与推荐侧的会话共现有关，也有隐私顾虑 |
