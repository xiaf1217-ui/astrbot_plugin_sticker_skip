# 表情包免读（astrbot_plugin_sticker_skip）

发**图片**时照常读图，发**表情包**时不把图送进视觉模型——只留一句文字标记。

## 安装

1. 把整个文件夹放进 `AstrBot/data/plugins/`，目录名保持 `astrbot_plugin_sticker_skip`
2. 重启 AstrBot，或在面板「插件管理」里点重载
3. 在插件配置里按需调整开关（默认全部生效）

## 它解决什么

QQ 里的表情包/动画表情在 OneBot 里仍然是 `image` 段，AstrBot 默认会把它们和普通图片一样处理（图片转述或直接进视觉模型），于是模型开始"看图说话"。

本插件在 `on_waiting_llm_request` 阶段（早于图片转述）按位置比对原始消息段，把带表情包标记的图片换成 `[表情包]`，正常照片/截图不受影响。

判断依据（任一命中即算表情包）：

- `sub_type == 1`（QQ 动画表情/超级表情）
- `sub_type == 7`（QQ 自带小黄脸表情，例如 `[嘿嘿]`）
- 存在 `emoji_id` 或 `emoji_package_id`（商城表情）
- `summary` 为 `动画表情`、`[动画表情]`、`[表情]`、`[超级表情]`、`[商城表情]`
- `summary` 是形如 `[嘿嘿]` 的方括号表情名（`[图片]` 除外）

## 配置

| 项 | 默认 | 说明 |
|---|---|---|
| `enabled` | true | 总开关 |
| `enable_private` | true | 私聊生效 |
| `enable_group` | true | 群聊生效 |
| `skip_sticker` | true | 不读表情包 |
| `skip_gif` | false | 额外跳过 .gif（有些表情包没有标记） |
| `mode` | marker | `marker` 换文字 / `remove` 直接删 |
| `marker_text` | `[表情包]` | 替换后的文字 |

常见组合：

- 只想在群里不读表情包：`enable_group=true`、`enable_private=false`
- 只想在私聊不读：反过来
- 两边都不读：都开（默认）

## 注意

- 原始消息段数量与组件数量对不上时（例如别的插件合并了多条消息），**本次不过滤**，宁可多读一张也不误删真照片。
- 只在 `aiocqhttp`（NapCat / Lagrange 等 OneBot v11 实现）下带表情包标记；其他平台会当作普通图片处理。
- `mode=remove` 时，如果用户只发了一个表情包，消息会变空，模型不会被调用，也就不会回复。
