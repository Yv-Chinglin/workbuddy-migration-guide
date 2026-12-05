# WorkBuddy 跨版本对话数据迁移实战（国际版 → 国内版）

## ⚠️ 阅读前必读：适用范围与内容性质

**本仓库全部内容由 AI 助手生成或整理**（含文档、脚本、验证记录与日志整理稿），非人工撰写、非 WorkBuddy 官方发布，亦未经厂商或独立第三方审计。**请自行判断可用性**：核对自身版本与环境、先在测试环境或数据副本上验证、自行完整备份，并自行承担使用风险。AI 生成内容可能包含错误、过时信息或推断性结论；文中已尽力标注「事实 / 推断 / 未核实」，但不保证完备。作者与生成方不对数据损失负责。

**本次迁移成功的版本组合（唯一实测环境）**：

| 项 | 值 |
|---|---|
| 操作系统 | Windows（win32） |
| 迁出端 | 国际版 WorkBuddy AI **5.11.7**（数据根 `.workbuddy-ai`） |
| 迁入端 | 国内版 WorkBuddy **5.12.2**（数据根 `.workbuddy`），内置 Python 3.13.12 |
| 迁移日期 | 2026-12-02 |
| 数据库 | SQLite `workbuddy.db`；源 24 / 目标 27 条 drizzle 迁移，两端 `sessions` 均 42 列 |
| 成功口径 | `sessions 58 / visible 52`、56/56 源会话 ID 命中、344/344 正文 SHA-256 一致 |

**适用范围限制**：上述结论**仅在该版本组合下实测成立**。其他版本、跨平台、不同账号体系，或 schema 变更（列增减、`projects/` 目录名算法、edge-sync 可见性逻辑）均**未经验证，不可直接套用**。导入会写数据库且不可逆；脚本中的 `<SOURCE_UID>` 等为占位符，**不可直接运行**。

---

一次**同机、跨账号、跨版本**的 WorkBuddy 对话数据迁移全过程记录：从 `.workbuddy-ai` 迁出 56 条会话，导入国内版 `.workbuddy`，并通过全量实证验证。

## 这次做了什么

| 项目 | 结果 |
|---|---|
| 源数据 | 56 条会话（可见 51 / 已删 5）、344 个正文文件、25 个工作区记忆 |
| 目标 | 国内版新账号（目标端原有 2 条会话 / 可见 1） |
| 导入后 | `sessions 58 / workspaces 58 / session_usage 51 / spaces 0 / visible 52` |
| 验证 | 56/56 会话 ID 命中、344/344 正文 SHA-256 一致、56/56 `cwd` 目录存在 |
| 失败 | 首次 `--apply` 因 `BadZipFile` 崩溃，定位后修复并沙盒验证幂等性 |
| 最终 | 全量核查通过，回滚资产保留 |

## 快速导航

| 文档 | 内容 |
|---|---|
| [00 经验总结](docs/00-经验总结.md) | **建议先读**：决策依据、失败根因、可复用规律 |
| [01 前期准备报告](docs/01-前期准备报告.md) | 迁出侧的只读体检与快照 |
| [02 导入行动指南](docs/02-导入行动指南.md) | 给目标端执行者的操作契约与红线 |
| [03 阶段交接说明](docs/03-阶段交接说明.txt) | 一键导入 / 回滚的交接记录 |
| [04 卸载风险评估](docs/04-卸载风险评估.md) | 强力卸载器的三个误伤通道 |
| [05 验证记录](docs/05-验证记录.md) | 全量数字与证据索引 |
| [06 隐私与脱敏说明](docs/06-隐私与脱敏说明.md) | 本仓库排除了什么、替换了什么 |
| [NOTICE 来源引用与许可](NOTICE.md) | 逐条来源、许可判定与第三方署名 |

## 可复用文件

| 路径 | 用途 |
|---|---|
| `scripts/import_workbuddy.py` | 导入主脚本（含裸 SQLite / 内层 ZIP 自适应修复） |
| `scripts/pack_workspace_memory.py` | 工作区记忆补充包打包（参数化版） |
| `scripts/rollback_import.py` | 回滚：恢复 db 备份与 6 个身份文件 |
| `scripts/RUN-IMPORT.bat` / `ROLLBACK.bat` | 一键执行模板（需先填参数） |
| `evidence/` | 脱敏后的 dry-run、失败日志、成功日志、体检输出 |

> 脚本与文档中的 `<SOURCE_UID>`、`<SOURCE_WS_ROOT>` 等为**占位符**，需按本机环境替换；请勿直接运行。

## 红线（摘要）

1. 导入前**完全退出** WorkBuddy（含托盘与后台进程）。
2. 先 `--dry-run`，再 `--apply`；每一步核对数字。
3. 不整库覆盖 `workbuddy.db`；不清 `deleted_at`；不造 UID。
4. 不导入 `__workbuddy_drizzle_migrations`、`migration_meta`、`local_skills`、`skill_sync_meta`、`cloud_sync_ledger`。
5. **快照包含登录态 / 凭证，只留本机**，绝不上传网盘、邮件或公开仓库。
6. 备份范围要覆盖 db + 身份 / 记忆文件；脚本自动备份只覆盖 db。

## 资料来源

逐条来源、引用性质与许可判定见 **[NOTICE.md](NOTICE.md)**。摘要：

| 编号 | 来源 | 引用性质 |
|---|---|---|
| **S1** | [华为云社区博客](https://bbs.huaweicloud.com/blogs/495537)（2026-10-08，作者 `yd_271272731`） | 「三层数据结构」等**概念参考**，零代码 / 零成段文字复制 |
| **S2** | [`iroha3/backup-workbuddy`](https://github.com/iroha3/backup-workbuddy)（一手 `LICENSE` = MIT） | 迁移手册**方法引用**，代码未复制进本仓库 |
| **S3** | HiBit Uninstaller 第三方教程（多来源，未核实一手文档） | 卸载器残留扫描机制转述 |

> S1 文中 `workbuddy-asset-migration` 工具名与 `import.py --package ... --target auto` 命令，经 GitHub 搜索核实为**不存在**（`total_count=0`），本实践不依赖它。

## 许可

- **本仓库采用 MIT**，见 [LICENSE](LICENSE)。
- 第三方内容**不因本仓库 MIT 而被重新许可**，各自权利归原作者。
