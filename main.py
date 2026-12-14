"""表情包过滤：发图片照常读图，发表情包不送进视觉模型。

原理：AstrBot 的 Image 组件会丢掉 OneBot 的 sub_type / summary 字段，
但原始消息段里还有。这里在「等待调用 LLM」这一钩子（早于图片转述）里
按位置对上原始消息段，把表情包从消息链里换掉，后续就不会被识别成图片。
"""

import re
from collections.abc import Mapping

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.message_components import Image, Plain
from astrbot.api.star import Context, Star

# NapCat / OneBot v11 里表示「表情包」的 summary 文案
STICKER_SUMMARIES = {
    "动画表情",
    "[动画表情]",
    "[表情]",
    "[超级表情]",
    "[商城表情]",
}
# QQ NT 的 picSubType：0=普通图片，1=动画表情/表情包，7=QQ 自带小黄脸表情（如 "[嘿嘿]"）
STICKER_SUB_TYPES = {1, 7}
# QQ 小黄脸类表情的 summary 形如 "[嘿嘿]"；普通图片是 "[图片]"，不能算
_FACE_SUMMARY_RE = re.compile(r"\[[^\[\]]{1,12}\]")
DEFAULT_MARKER = "[表情包]"


def _as_int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def is_sticker_data(data: Mapping) -> bool:
    """判断单个 OneBot 图片段是不是表情包/QQ 自带表情。"""
    if not isinstance(data, Mapping):
        return False
    if _as_int(data.get("sub_type")) in STICKER_SUB_TYPES:
        return True
    if data.get("emoji_id") or data.get("emoji_package_id"):
        return True
    summary = str(data.get("summary") or "").strip()
    if summary in STICKER_SUMMARIES:
        return True
    # 兜底：形如 "[嘿嘿]" 的 summary，说明是 QQ 表情渲染成的图片
    return bool(summary) and summary != "[图片]" and bool(_FACE_SUMMARY_RE.fullmatch(summary))


def is_gif_data(data: Mapping) -> bool:
    name = str(data.get("file") or data.get("url") or "")
    return bool(re.search(r"\.gif(?:[?#]|$)", name, re.IGNORECASE))


def image_flags(message, raw_message) -> list:
    """按位置给出每个顶层 Image 组件的 (是表情包, 是动图)。

    两边的数量对不上时（例如防抖插件合并了消息）就全部当普通图片，
    宁可多读一张图，也不要误删用户真正发的照片。
    """
    images = [c for c in (message or []) if getattr(c, "type", None) == "Image"]
    flags = [(False, False) for _ in images]
    if not images or not isinstance(raw_message, Mapping):
        return flags
    segments = raw_message.get("message")
    if not isinstance(segments, list):
        return flags
    datas = [
        seg.get("data")
        for seg in segments
        if isinstance(seg, Mapping)
        and seg.get("type") == "image"
        and isinstance(seg.get("data"), Mapping)
    ]
    if len(datas) != len(images):
        logger.debug(
            "[sticker_skip] 图片段数量不一致（原始 %s / 组件 %s），本次不过滤",
            len(datas),
            len(images),
        )
        return flags
    return [(is_sticker_data(d), is_gif_data(d)) for d in datas]


def filter_chain(
    chain,
    raw_message,
    *,
    skip_sticker: bool = True,
    skip_gif: bool = False,
    mode: str = "marker",
    marker_text: str = DEFAULT_MARKER,
):
    """返回 (新的组件列表, 被替换的数量)。"""
    chain = list(chain or [])
    flags = image_flags(chain, raw_message)
    if not any(sticker or gif for sticker, gif in flags):
        return chain, 0

    out = []
    index = 0
    removed = 0
    for comp in chain:
        if getattr(comp, "type", None) == "Image":
            sticker, gif = flags[index] if index < len(flags) else (False, False)
            index += 1
            if (skip_sticker and sticker) or (skip_gif and gif):
                removed += 1
                if mode != "remove":
                    out.append(Plain(marker_text or DEFAULT_MARKER))
                continue
        out.append(comp)
    return out, removed


def is_private_event(event) -> bool | None:
    """True=私聊，False=群聊，None=判断不出来（这种情况两个开关都按生效处理）。"""
    checker = getattr(event, "is_private_chat", None)
    if callable(checker):
        try:
            return bool(checker())
        except Exception:  # noqa: BLE001
            pass
    message_obj = getattr(event, "message_obj", None)
    msg_type = getattr(message_obj, "type", None)
    name = str(getattr(msg_type, "name", msg_type) or "").upper()
    if "GROUP" in name:
        return False
    if "FRIEND" in name or "PRIVATE" in name:
        return True
    return None


def scope_allowed(private: bool | None, *, enable_private: bool, enable_group: bool) -> bool:
    """按私聊/群聊开关决定这次要不要过滤。"""
    if private is True:
        return enable_private
    if private is False:
        return enable_group
    return enable_private or enable_group


class Main(Star):
    def __init__(self, context: Context, config: dict | None = None):
        super().__init__(context, config)
        self.config = config or {}

    def _cfg(self, key: str, default):
        value = (self.config or {}).get(key, default)
        return default if value is None else value

    # 注意：AstrBot 的 hook 是 priority 数字越大越先执行。
    # sugar_debounce 用 1000 会改写合并后的消息链（原始消息段就对不上了），
    # 所以这里必须比它早，保证看到的是平台刚送进来的原始消息。
    @filter.on_waiting_llm_request(priority=100000)
    async def strip_stickers(self, event: AstrMessageEvent):
        try:
            if not bool(self._cfg("enabled", True)):
                return
            private = is_private_event(event)
            if not scope_allowed(
                private,
                enable_private=bool(self._cfg("enable_private", True)),
                enable_group=bool(self._cfg("enable_group", True)),
            ):
                return
            message_obj = getattr(event, "message_obj", None)
            chain = getattr(message_obj, "message", None)
            if chain is None:
                return

            components = getattr(chain, "chain", None)
            if components is None:
                components = list(chain)

            image_count = sum(
                1 for c in components if getattr(c, "type", None) == "Image"
            )
            raw_message = getattr(message_obj, "raw_message", None)
            new_components, removed = filter_chain(
                components,
                raw_message,
                skip_sticker=bool(self._cfg("skip_sticker", True)),
                skip_gif=bool(self._cfg("skip_gif", False)),
                mode=str(self._cfg("mode", "marker")).strip().lower(),
                marker_text=str(self._cfg("marker_text", DEFAULT_MARKER) or DEFAULT_MARKER),
            )
            if removed:
                if hasattr(chain, "chain"):
                    chain.chain = new_components
                else:
                    message_obj.message = new_components
                logger.info(
                    "[sticker_skip] 已忽略 %s 张表情包图片（本条共 %s 张图）",
                    removed,
                    image_count,
                )
            elif image_count:
                # 有图但一张都没被识别成表情包：把原始段类型记下来，方便排查
                segments = []
                if isinstance(raw_message, Mapping) and isinstance(
                    raw_message.get("message"), list
                ):
                    segments = [
                        str(seg.get("type"))
                        + (
                            f"(sub_type={seg.get('data', {}).get('sub_type')},"
                            f"summary={seg.get('data', {}).get('summary')!r})"
                            if isinstance(seg, Mapping)
                            and isinstance(seg.get("data"), Mapping)
                            else ""
                        )
                        for seg in raw_message["message"]
                        if isinstance(seg, Mapping)
                    ]
                logger.info(
                    "[sticker_skip] 本条 %s 张图均未识别为表情包；原始段=%s",
                    image_count,
                    segments or raw_message.__class__.__name__,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[sticker_skip] 过滤表情包失败：%s", exc)
