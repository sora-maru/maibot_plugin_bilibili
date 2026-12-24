# 移植版验证记录

## 1.5.0：免打扰时段、WebUI 可视化过滤与运行状态诊断（2026-12-24）

- `pytest tests -q`：Python 3.13 / SDK 2.23.0，**140 项全部通过**；注入真实 SDK 2.24.0 后同样 **140 项全部通过**。
- 新增并通过单元测试覆盖：免打扰跨午夜/同日/边界/非法时间判定、`mute_at_all` 仅抑制 `@全体` 并保留个人提醒、`delay` 暂缓入队与到点自动补发、`deferred` 首次发送失败重试计数与 `retry_max_attempts=0` 告警、`page_state` 结构化过滤字段与脱敏 `diagnostics`（显式断言无凭据明文泄露）、`page_pending_bulk` 批量重试与仅清除失败记录、全部 6 个中文配置分组 33 个字段中文化校验。
- `ruff check --select F .` 与 `git diff --check` 通过；`tools/check_host_contract.py` 在未修改 MaiBot `v1.5.0` 源码下完成 Host `1.4.4/1.4.7/1.4.10/1.4.11/1.5.0` × SDK `2.23.0/2.24.0` 共 10 组契约矩阵，**0 错误、0 警告**，21 个组件注册与 `PluginLoader` 隔离导入全部通过。
- `tools/check_webui.py` 使用 MaiBot `v1.5.0` 真实 WebUI SDK / CSP / iframe sandbox 与 Edge headless 完成 1280px 与 390px 浏览器交互验证（各 22 次请求，最大桥接并发 1，无横向溢出、无脚本错误），覆盖运行诊断卡片、可视化过滤与 `@全体` 勾选回填、含空格正则转义保存、清空表单、`deferred` 暂缓展示及批量操作，并目视核对桌面与手机端截图。
- `tools/package_plugin.py` 从干净提交构建并校验 `maibot-plugin-bilibili-1.5.0.zip` 的逐文件 SHA-256 与 CRC。
- 静态/模拟验证未覆盖真实 MaiBot `1.5.0` 完整进程、SnowLuma `1.3.3` 适配器、真实 B站/QQ 账号端到端扫码、真实免打扰时钟等待、群推回执与真实浏览器图片渲染。

## 1.4.1：动态解析、风控与多群渲染复用（2026-12-24）

- `pytest tests -q`：Python 3.13 / SDK 2.23.0，**133 项全部通过**；注入真实 SDK 2.24.0 后同样 **133 项全部通过**。
- 新增并通过空转发节点、`major/opus/summary/desc` 缺失回退、批量直播风控单次计数、普通网络异常保留计数、b23 代理透传、DataManager 写锁、同 UID 多聊天动态/开播/下播渲染复用及临时图片清理、内置 PNG 压缩体积校验。
- `ruff check --select F .`、`git diff --check` 通过；Host `1.4.4/1.4.7/1.4.10/1.4.11/1.5.0` × SDK `2.23.0/2.24.0` 契约矩阵 10 组通过（0 错误、0 警告）。
- `tools/package_plugin.py` 在提交后使用 Git archive 校验逐文件 SHA-256、CRC 和 ZIP 内容。
- 静态/模拟验证未覆盖真实 MaiBot 进程、真实 B站账号风控响应、真实 QQ 群/私聊回执和真实浏览器图片渲染；未执行真实网络投递。

## 1.4.0：功能升级与工程验证（2026-12-23）

- `pytest tests -q`：Python 3.13 / SDK 2.23.0，共 89 项全部通过；使用 `MAIBOT_PLUGIN_SDK_PATH` 切换 SDK 2.24.0 后同样 89 项全部通过。
- `ruff check --select F .` 与 `git diff --check` 通过。
- `tools/check_host_contract.py` 使用未修改 MaiBot v1.5.0 源码完成 Host `1.4.4/1.4.7/1.4.10/1.4.11/1.5.0` × SDK `2.23.0/2.24.0` 共 10 组 Manifest 校验，0 错误、0 警告；WebUI Schema、9 项能力、20 个组件、`PluginRunner._build_plugin_registration_payload`、`PluginLoader` 隔离导入全部通过。
- `tools/check_webui.py` 使用 MaiBot v1.5.0 的真实 WebUI SDK/CSP/iframe sandbox 和 Edge headless 验证桌面 1280px、手机 390px；搜索、聊天筛选、测试推送、扫码轮询、退出登录、重试/清除交互通过，最大桥接并发 1、无脚本错误、无横向溢出。
- 尚未在真实运行的 MaiBot、SnowLuma、QQ/B站账号中联调真实扫码、风控响应、群推回执和图片渲染；上述浏览器接口为宿主 SDK 夹具，真实 WebUI 结构与 CSP 为原始宿主源码。

## 1.3.0：MaiBot 1.5.0 与 SDK 2.24.0 适配验证（2026-12-21）

- **上游版本核查**：
  - MaiBot `v1.5.0`（2026-12-20，提交 `63208b6c22e29d8a2918e9624ab1ee3222bbcee7`，Dashboard `1.10.12`，要求 `maibot-plugin-sdk>=2.24.0`、`pillow>=12.3.0`、`aiohttp>=3.14.3`）；
  - MaiBot Plugin SDK `v2.24.0`（2026-12-09）；
  - SnowLuma 适配器 `v1.3.3`（核对 `adapter.snowluma.group.get_group_member_info`、`group.get_group_at_all_remain`、`action.call` 别名与签名）。
- **静态检查与单元测试（模拟宿主 RPC）**：
  - 在独立隔离环境下分别使用真实 **SDK 2.24.0** 与 **SDK 2.23.0** 运行全量 **58 项 pytest 回归测试**，全部通过；
  - 新增用例覆盖：`v1.4.11`/`v1.5.0` `post_delivery_errors` 已送达不误重试、多账号场景管理员私聊告警透传 `account_id`/`scope` 路由、全部 6 个配置分组 28 个字段的简体中文标签与说明校验；
  - `ruff check --select F` 与 `git diff --check` 通过。
- **真实 MaiBot v1.5.0 源码级契约验证**：
  - 使用未修改的 **MaiBot v1.5.0** `ManifestValidator` 校验 Host `1.4.4`/`1.4.7`/`1.4.10`/`1.5.0` × SDK `2.23.0`/`2.24.0` 共 8 组组合以及与 `v1.5.0` `pyproject.toml` 的 Python 依赖重叠，全部 **0 错误、0 告警**；
  - 核对 `v1.5.0` `capabilities/registry.py`、`core.py`、`data.py`、`components.py`、`render.py`、`upload_store.py` 与 `chat.receive.after_process` Hook，本插件声明的 9 项能力与契约全部匹配；
  - 使用未修改的 **MaiBot v1.5.0**（及下界 `v1.4.7`）`load_webui_extension`、`PluginRunner._build_plugin_registration_payload` 与 `PluginLoader` 验证 16 个组件（`TOOL: 5`、`COMMAND: 1`、`API: 9`、`HOOK_HANDLER: 1`）注册、WebUI 参数绑定及隔离加载与卸载清理，全部通过；
  - 使用 Edge / Playwright 载入真实 **MaiBot v1.5.0** WebUI SDK、CSP 与 iframe sandbox 验证管理页桌面端与 390px 手机端渲染和按钮交互，无脚本异常且无横向溢出。
- **尚未在真实运行态实测的路径**：
  - 尚未在真实运行中的 MaiBot `1.5.0` 完整进程、SnowLuma `1.3.3` 适配器与真实 QQ / B站账号环境中端到端联调（含真实多账号私聊路由、真实浏览器 `render.html2png` 渲染、真实群推失败恢复及真实 B站风控/扫码）。

## 1.2.0：非阻塞自动重试、失败私聊管理员与文档优化（2026-12-10）

- **55 项 pytest 回归测试全部通过**（Python 3.13 / SDK 2.23.0 / Pillow 13.0.0），覆盖：
  - 动态及直播发送失败后立即推进游标并入后台重试队列，**同一轮次与后续轮次新推送完全不被阻塞**；
  - 定时重试按配置间隔（默认 60 秒）执行、未到期不提前重发、重试成功后自动清除记录并更新最近成功时间戳；
  - 重试达到配置上限（默认 3 次）仍失败后停止自动重试并私聊通知配置的插件管理员（支持复用已有私聊流与 `chat.open_session` 兜底），且可按配置修改间隔、重试次数（含设为 0）及关闭管理员提醒；
  - 兼容旧版无 `payload` 残留 `pending_deliveries`（不再阻塞新推送，支持手动清除）、WebUI `page_state` 不暴露内部 `payload`、`page_pending` 按 `task_id` 立即重试与清除、删除订阅同步清理重试记录；
  - 新增 3 项配置在 `build_config_schema()` 中具备中文标签与默认值验证。
- 使用未修改的 **MaiBot v1.4.10** 与 **MaiBot v1.4.7** 原始 `PluginManifest` 模型和 `load_webui_extension` 校验 1.2.0 清单、Host/SDK 区间（含 SDK 2.23.0 与 2.24.0）以及 16 个组件与 WebUI 动作参数绑定，全部通过。
- 在 Edge / Playwright 中使用真实 **MaiBot v1.4.10** WebUI SDK、CSP 与 iframe sandbox 验证更新后的管理页（桌面端 + 390px 手机端），验证重试中/重试耗尽展示、立即重试与清除记录交互、无脚本异常及无横向溢出。
- `ruff check --select F` 通过。
- **尚未实机验证**：尚未在用户真实运行的 MaiBot、SnowLuma 适配器与真实 QQ 账号环境中端到端验证群推失败恢复及真实管理员私聊送达。

## 1.1.0：MaiBot 1.4.7 适配验证（2026-11-20）

- 最新正式 Release 核查：MaiBot v1.4.7（2026-11-18）、Plugin SDK v2.23.0（2026-11-14）、SnowLuma 适配器 v1.3.1（2026-11-10）。
- 参考源码：MaiBot `b7f36825463413c47e61d44fe8a93427f6fe5a6f`；SDK `f9984673d7e6061832e9306cf0e0daaf375f0f91`；适配器 `2583f411c33b1e58a5e7d837a95fa283072e5842`。
- 适配器1.3.1最低支持 MaiBot 1.4.4；仍提供本插件调用的群成员查询、@全体余量和 SnowLuma action API。本插件据此提高适配器依赖下限。
- manifest 兼容范围更新至宿主1.4.4–1.4.99、SDK 2.23.0–2.x；Python最低版本与 MaiBot 1.4.7 对齐为3.12。
- 在 MaiBot 1.4.7 原始 Manifest Pydantic 模型、WebUI loader 和 SDK 2.23.0 下验证插件配置及组件注册；Pillow 13.0.0 环境的51项图片与插件测试全部通过。
- 尚未连接用户实际 MaiBot 1.4.7、SnowLuma 和 QQ 账号做实机联调。

## 1.0.4：Pillow 13 兼容修复（2026-11-16）

- 修复触发条件：升级 MaiBot 后共享环境安装 Pillow 13.0.0，旧插件在依赖准备阶段因 `Pillow>=11,<13` 被拒绝加载。
- `_manifest.json`、`requirements.txt` 和 `pyproject.toml` 统一使用 `Pillow>=11`。宿主已有的13.0.0满足新声明，无需降级或替换共享环境。
- 在独立虚拟环境实际安装 **Pillow 13.0.0**，配合 SDK 2.23.0 / Python 3.13 执行 **51项测试，全部通过**：原有42项回归测试，加上9项图片兼容用例。
- 图片兼容用例覆盖 RGB、RGBA、调色板、16位PNG头像缩放和转换、JPEG EXIF方向、WebP、二维码PNG、超长图判断及损坏图片拒绝。
- `pip check` 通过，三个依赖声明一致性及Pillow 11/12/13版本接受性检查通过。目标宿主Manifest / WebUI校验与安装包逐文件哈希检查通过。
- 没有更改共享环境、用户运行配置、订阅或登录数据。尚未进入用户升级后的实际MaiBot实例运行；本次测试不代表新版宿主的全部功能均已验证。

## 既往版本验证记录

以下条目记录对应旧插件版本时的历史检查结果，不代表旧 MaiBot 版本属于 1.1.0 的目标支持范围。

2026-11-09 更新至1.0.3：依据维护者提供的上游AGPL-3.0确认，根目录新增完整LICENSE，插件清单及pyproject.toml统一声明AGPL-3.0-only。许可证全文取自 SPDX license-list-data 的 AGPL-3.0-only.txt，检查标准标题、版本日期和第13条内容。目标宿主Manifest与WebUI声明校验通过；本次仅更新授权和发布元数据，未改动功能代码，未重复执行行为测试。安装包逐文件SHA-256校验通过。

初版验证日期：2026-11-05。初版插件版本：1.0.0。

2026-11-06 更新至 1.0.1：配置页6个分组、25个字段均提供中文显示名；通过 SDK 2.16.0 生成的实际配置 Schema 检查中文标签，确认配置键和默认值兼容。重新执行目标宿主 Manifest / WebUI 校验，并校验新版安装包内容与 SHA-256。

2026-11-06 更新至 1.0.2：插件ID改为 `github.sora-maru.bilibili`，补充旧ID数据目录迁移说明。文字推送模板、转发原文模板及摘要提示词均改为多行输入，保留6个中文分组和25个中文字段。执行当时 MaiBot 1.3.16 模型路由函数，确认留空映射到 `utils`、`replyer` 映射到回复任务、已配置模型名映射到直选模型。重新执行42项回归测试、目标宿主清单与WebUI校验，均通过。三种卡片样式已生成独立预览图。

## 固定参考源码

| 项目 | 版本 / 提交 |
| --- | --- |
| AstrBot Bilibili 插件 | metadata v1.7.2；`90c459fd3495b0926777e7ee0b26574d7748f0c5` |
| MaiBot latest target | v1.4.7；`b7f36825463413c47e61d44fe8a93427f6fe5a6f` |
| MaiBot 1.3 reference | v1.3.16；`fe88ec6b6053e40eaf430cb5ba7ed7e805add2cb` |
| MaiBot Plugin SDK | v2.23.0；`f9984673d7e6061832e9306cf0e0daaf375f0f91` |
| SnowLuma 适配器 | v1.3.1；`2583f411c33b1e58a5e7d837a95fa283072e5842` |
| SnowLuma | v2.4.0；`e44e4ced17c5911b9aa9db449ba29f2d9e567d2a` |

## 已执行验证

- **51 项 pytest 测试通过**。使用 SDK 2.23.0 和 Pillow 13.0.0，通过真实 SDK `PluginContext` 发送能力请求，由模拟宿主返回目标版本形状的 RPC 响应，没有模拟或安装 AstrBot。
- 覆盖插件组件收集、配置 Schema、订阅初始化、历史动态基线、持久化去重、失败后的基线恢复、不同聊天隔离和同 UID 请求共享。
- 覆盖类型与正则过滤、视频标题过滤、普通成员管理权限、管理员私聊登录限制、个人 @ 不覆盖原过滤条件、网页完整替换和删除订阅状态。
- 覆盖动态投递确认、未确认时不推进游标、不自动重试、ack/retry 后恢复、进程重启仍保留待确认状态、单轮数量限制。
- 覆盖开播/下播、直播状态提交、下播不 @、下播过滤、合并转发之外的真实 @。
- 覆盖扫码登录结果持久化和二维码清理、登出后恢复配置凭据、卡片PNG响应处理和临时图清理、头像上传、番剧及视频工具桥接、摘要发送。
- 使用 MaiBot v1.4.7 **原始 Manifest Pydantic 模型**校验安装清单。为避免启动整套机器人，仅隔离掉宿主集成导入，执行原模型和校验器；结果通过。
- 使用 MaiBot v1.4.7 **原始 `load_webui_extension`** 读取 `webui.json` 和 HTML 页面，结果通过；所有网页 query/action 对应的 Python API 均已注册。
- Python 源码语法检查通过，确认无 `astrbot` 或 `src.*` 宿主内部模块依赖。
- 本地浏览器检查管理页桌面布局、390px 手机宽度及编辑/保存参数；使用模拟 `maibot` 桥，不代表已连接真实 MaiBot WebUI。
- 三套上游 HTML 卡片使用示例中文数据渲染并目视检查。按样式设置截图宽度，截图页面隐藏滚动条以防右边缘被挤压。此验证检查模板排版，不代表已启动用户的宿主渲染服务。
- 检查 SnowLuma v2.4.0 文件上传实现及其 Base64 测试，确认无需共享本地文件路径；检查适配器1.3.1 API 别名和发送确认约定。

## 本地测试主要依赖

Windows / Python 3.13；maibot-plugin-sdk 2.23.0；bilibili-api-python 17.4.2；curl_cffi 0.17.0；aiohttp 3.14.5；Jinja2 3.1.6；Pillow 13.0.0；qrcode 8.2；pydantic 2.14.3；pytest 9.2.0。

安装时可按清单允许范围选择兼容版本，具体本地验证版本见随包 `requirements-tested.txt`。

## 尚未实机验证

- 在用户实际 MaiBot 1.4.7 实例中加载、热重载和展示管理页。
- 用户实际 QQ 群/私聊中的图片、合并转发、@全体、文件上传、回执与待确认恢复。
- 使用真实 B站账号扫码、凭据自动刷新和实际动态/直播更新。
- 用户配置模型的工具选择、视觉摘要和 MaiSaka 历史效果。

本地测试证明插件接口和状态逻辑可运行；B站接口、QQ投递及部署网络环境仍需安装后联调。

## 重跑测试

在与插件依赖兼容的 Python 环境中，安装 `maibot-plugin-sdk==2.23.0`、`requirements.txt` 以及 `pytest pytest-asyncio`，然后从插件目录执行：

```text
python -m pytest tests -q
```

