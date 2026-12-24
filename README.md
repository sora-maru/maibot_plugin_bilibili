# Bilibili for MaiBot

给 MaiBot 用的哔哩哔哩（B站）插件，移植自 [Soulter/astrbot_plugin_bilibili](https://github.com/Soulter/astrbot_plugin_bilibili)，已针对 MaiBot 和 SnowLuma 适配。

当前版本：**1.5.0**｜插件 ID：`github.sora-maru.bilibili`｜支持 **MaiBot 1.4.4–1.5.x**、**SDK 2.23.0–2.24.0+**、**SnowLuma 适配器 1.3.1+**（Python ≥ 3.12）。

## 它能做什么

- **订阅 UP 主动态与直播**：支持视频、图文、纯文字、专栏、转发动态和开播/下播提醒，可按类型或关键词过滤，并支持 `@全体` 或单独 `@指定成员`。
- **发链接自动解析**：群里发 BV 号、B站视频链接、b23.tv 短链或 B站小程序卡片时，自动回复视频标题、UP 主和播放点赞数据。
- **精美图片卡片**：内置三套卡片模板，可自定义头像；图片渲染不可用时自动退回文字加原图。
- **失败自动重试不卡消息**：某条推送失败不会堵塞后面的新动态，后台默认每 **1 分钟**自动重试一次，最多重试 **3 次**；3 次都失败会自动私聊提醒管理员（均可在配置页修改）。
- **登录与风控保护**：412、-352 等连续风控会指数退避并私聊管理员；扫码凭据使用 AES-256-GCM 加密保存，旧版明文会自动迁移。
- **更高效的轮询**：直播状态按最多 50 个 UID 批量查询；订阅会缓存并展示 UP 主昵称，支持搜索、聊天筛选和一键测试推送。
- **网页扫码登录**：WebUI 可直接生成二维码、轮询登录状态并安全退出，无需在群聊中操作。
- **免打扰时段**：可配置按本地时间（支持跨午夜，如 `23:00`–`08:00`）仅取消群 `@全体`，或将夜间推送暂缓至免打扰结束后自动补发。
- **网页管理 + 运行诊断 + AI 能力**：WebUI 支持可视化勾选过滤项与提醒、脱敏运行状态与退避诊断、批量重试/清除失败记录；可选开启 AI 动态摘要，并提供 B站热门视频、UP 主动态、番剧查询等工具。

## 三步快速上手

### 1. 安装插件

在 MaiBot 插件管理中直接填写仓库地址安装：

```text
https://github.com/sora-maru/maibot_plugin_bilibili
```

如果手动下载压缩包安装：解压后把里面包含 `plugin.py` 的文件夹命名为 `maibot_plugin_bilibili`，直接放进 MaiBot 的 `plugins/` 目录（不要多套一层目录）。

> 只需要 MaiBot 现有的 QQ 连接，不需要在本插件里重新填 QQ 或 SnowLuma 的地址和 Token。如提示缺依赖，在运行 MaiBot 的 Python 环境中执行 `python -m pip install -r plugins/maibot_plugin_bilibili/requirements.txt`。

### 2. 设置管理员并登录 B站

1. 在 MaiBot 插件配置页面的 **「权限管理 → 插件管理员」** 中，填入你的 QQ 号（可填多个）。
2. 在 WebUI「B站账号登录」中扫码，或用管理员账号**私聊**机器人发送 `/bili_login`。
   - 也可以在 **「账号与网络 → 哔哩哔哩登录凭据」** 中手动填 `SESSDATA`（如果两者都有，优先使用扫码登录的凭据）。

### 3. 添加订阅

先让机器人在目标群或私聊里收到至少一条消息，然后任选一种方式添加：

- **群里直接发命令**：发送 `/bili_sub UP主的UID`，例如 `/bili_sub 123456`。
- **网页端操作**：打开 MaiBot WebUI 左侧的 **「Bilibili 订阅管理」**，选好聊天并输入 UID 保存。
- **测试效果**：发送 `/bili_sub_test UP主的UID`，立刻发一条最新动态看看排版效果（不会影响正式推送记录，也不会 `@人`）。

> 首次订阅后只会推送**之后新发的**动态，不会把历史旧动态一股脑刷屏发出来。

## 常用命令

| 命令 | 作用 | 谁可以用 |
| --- | --- | --- |
| `/bili_help` | 查看全部命令和参数说明 | 所有人 |
| `/bili_sid` | 查看当前群/私聊的聊天流 ID | 所有人 |
| `/bili_sub UID [过滤/提醒]` | 添加或修改当前聊天的订阅（别名 `/订阅动态`） | 群主/群管/插件管理员 |
| `/bili_sub_list` | 查看当前聊天订阅了哪些 UP 主（别名 `/订阅列表`） | 所有人 |
| `/bili_sub_del UID` | 取消订阅该 UP 主（别名 `/订阅删除`） | 群主/群管/插件管理员 |
| `/bili_sub_test UID` | 发送最新动态测试渲染效果（别名 `/订阅测试`） | 群主/群管/插件管理员 |
| `/bili_sub UID at_sub` | 把自己加入该 UP 主的个人 `@提醒` 名单 | 任意群成员（需群里已订阅该 UP） |
| `/bili_sub UID unat_sub` | 把自己移出个人 `@提醒` 名单 | 任意群成员 |
| `/bili_login` / `/bili_logout` | 私聊扫码登录 / 退出 B站账号 | 插件管理员 |
| `/bili_card_style [样式名]` | 查看或切换卡片样式（别名 `/卡片样式`） | 插件管理员 |
| `/bili_pending` | 查看当前聊天待重试或失败的推送记录 | 群主/群管/插件管理员 |
| `/bili_pending UID retry` | 手动立即重试该 UP 主的失败推送 | 群主/群管/插件管理员 |
| `/bili_pending UID ack` | 清除该 UP 主的失败/重试记录 | 群主/群管/插件管理员 |
| `/bili_global_list` / `sub` / `del` | 跨群查看、添加、删除指定聊天流的订阅 | 插件管理员 |

### 过滤和 `@提醒` 怎么用？

在 `/bili_sub UID` 后面用空格加上想屏蔽的类型或提醒方式即可。例如：

```text
/bili_sub 123456 lottery forward 广告 live_atall
```

这句话的意思是：订阅 UID `123456`，**不推送**抽奖（`lottery`）、转发（`forward`）和包含“广告”字样的动态，**开播时 `@全体`**（`live_atall`）。

- **常用屏蔽词**：`forward`（转发）、`lottery`（抽奖）、`forward_lottery`（转发抽奖）、`video`（视频）、`draw`（图文）、`article`（专栏）、`live`（全部直播通知）、`live_end`（仅关闭下播通知）。其他词会按关键词/正则屏蔽。
- **提醒选项**：`at_all`（动态和开播都 `@全体`）、`live_atall`（仅开播 `@全体`）、`at_sub` / `unat_sub`（个人订阅提醒）。下播不会 `@人`。
- 机器人 `@全体` 需要自己在群里有群管理员权限且当天有剩余次数，权限不足时会自动降级为普通消息。

## 推送失败自动重试与告警

在插件配置页面的 **「订阅推送」** 分组下，可以自由调整失败重试策略：

| 配置项 | 默认值 | 说明 |
| --- | --- | --- |
| 失败重试间隔（秒） | `60`（1 分钟） | 发送失败后等待多久再次尝试（可设 `5`～`3600` 秒） |
| 最大重试次数 | `3` 次 | 失败后自动重试几次；设为 `0` 表示不自动重试 |
| 重试失败私聊通知管理员 | 开启 | 达到最大重试次数仍失败时，自动私聊提醒「插件管理员」列表里的 QQ |

**不用担心卡消息**：某条动态或直播提醒发送失败后，只会被放进后台重试队列，**同一群和同 UP 主后面的新消息都会照常推送**。你也可以随时打开 WebUI 的 **「推送重试与失败记录」** 或用 `/bili_pending` 手动点「立即重试」或「清除记录」。

## 卡片样式预览

默认使用 **`template_2`（B站粉风格）**，可在 WebUI 订阅管理页用中文下拉框切换，或用 `/bili_card_style` 命令切换：

| 样式值 | 中文名称 | 风格说明 | 效果预览 |
| --- | --- | --- | --- |
| `template_2` | B站粉风格（默认） | 粉色作者栏、顶部横幅、白底正文、右侧二维码 | [查看大图](docs/previews/template_2.png) |
| `template_1` | 经典风格 | 粉紫渐变背景、圆角卡片、右侧二维码 | [查看大图](docs/previews/template_1.png) |
| `simple` | 简约风格 | 浅灰底色、白底简洁排版、保留二维码 | [查看大图](docs/previews/simple.png) |

![默认B站粉风格卡片示例](docs/previews/template_2.png)

## 进阶配置与常见问题

<details>
<summary>文字推送模板怎么填？（关闭图片卡片或渲染失败时生效）</summary>

「文字推送模板」和「转发原文模板」都是直接填模板内容，**留空就会使用内置格式**，不需要记任何预设名称。

可用占位符：`{name}` 作者、`{uid}` UP 主 UID、`{action}` 动作（如“投稿了新视频”）、`{title}` 标题、`{text}` 正文、`{url}` 链接。

简短示例：

```text
📣 {name} {action}
{title}
{text}
{url}
```

> 「转发原文模板」是给 B站“转发动态”里的原动态用的，和 QQ 合并转发开关无关。

</details>

<details>
<summary>AI 动态摘要怎么配置？（复用 MaiBot 已有模型）</summary>

开启 **「智能摘要 → 启用动态智能摘要」** 后，插件会直接复用 MaiBot 里已经配置好的模型，无需另填 API Key：

- **摘要使用的模型**：
  - **留空**（推荐）：使用 MaiBot 的 `utils` 辅助任务模型；
  - 填 **`replyer`**：使用日常聊天的回复任务模型；
  - 填 **具体模型名称**：填写你在 MaiBot 模型配置里起的 `name`（不是服务商的 model ID）。
- **摘要包含图片内容**：默认关闭，开启需要你选的模型支持看图（视觉能力）。
- **摘要提示词**：留空使用默认提示词；自定义时记得保留 `{content}`，插件会把它替换成动态正文。

</details>

<details>
<summary>升级、数据位置与旧版问题排查</summary>

- **数据保存在哪**：订阅列表和重试队列保存在 `data/plugins/github.sora-maru.bilibili/subscriptions.json`，自定义头像在同一目录的 `custom_logo.png`。更新插件时先停用插件、覆盖插件目录并保留 `config.toml` 和数据目录即可。
- 登录凭据单独保存在同目录的 `credential.bin` 与 `credential.key`，请像保护 `subscriptions.json` 一样备份并限制目录权限；可用环境变量 `BILI_MASTER_KEY` 指定 base64 编码的 32 字节密钥。
- **从极早期的 1.0.0 / 1.0.1 升级**：当时插件 ID 曾变更过，若要保留旧订阅，把旧目录 `data/plugins/veeotech.bilibili/` 下的 `subscriptions.json` 和 `custom_logo.png` 复制到新目录 `data/plugins/github.sora-maru.bilibili/` 后重启即可。
- **旧版提示 Pillow 冲突**：1.0.4 及以上版本已改为 `Pillow>=11`，直接升级到最新版即可，无需降级宿主 Pillow。
- **卡片渲染失败**：图片卡片依赖 MaiBot 的浏览器渲染服务（`render.html2png`）；如果宿主未启用浏览器渲染，插件会自动改发文字 + 原图，不影响正常推送。

</details>

<details>
<summary>验证说明与开源许可证（AGPL-3.0-only）</summary>

- **验证范围**：双 SDK 全量测试、MaiBot 1.5.0 原始清单与 WebUI Schema、Runner 注册、PluginLoader 隔离加载，以及 Edge 桌面/手机沙箱交互（详见 [VALIDATION.md](VALIDATION.md)）。真实账号、QQ 投递与风控仍需安装后实测。更新历史见 [CHANGELOG.md](CHANGELOG.md)。
- **许可证**：本项目采用 **GNU Affero General Public License v3.0 only（AGPL-3.0-only）**，全文见 [LICENSE](LICENSE)，上游及第三方署名见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

</details>
