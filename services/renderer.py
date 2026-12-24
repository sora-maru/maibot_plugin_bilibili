import asyncio
import base64
import uuid
from pathlib import Path
from typing import Any, Dict

from jinja2 import Environment, BaseLoader, select_autoescape

from ..log import logger

from ..core.constant import (
    BANNER_PATH,
    CARD_TEMPLATES,
    DEFAULT_TEMPLATE,
    get_template_path,
)
from ..core.models import RenderPayload
from ..core.utils import create_qrcode, image_to_base64, parse_rich_text


def load_template(style: str) -> str:
    """加载指定样式的模板内容"""
    path = get_template_path(style)
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


class Renderer:
    """
    负责将动态数据渲染成图片。
    """

    def __init__(self, context, cache_dir, rai: bool = True, style: str = DEFAULT_TEMPLATE):
        """
        初始化渲染器。
        """
        self.context = context
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._render_lock = asyncio.Lock()
        self.env = Environment(loader=BaseLoader(), autoescape=select_autoescape(default=True))
        self.rai = rai
        self.style = style
        # 预加载所有模板
        self._templates: Dict[str, str] = {}
        self._load_all_templates()

    def _load_all_templates(self):
        """预加载所有注册的模板"""
        for template_id in CARD_TEMPLATES:
            try:
                self._templates[template_id] = load_template(template_id)
            except Exception as e:
                logger.warning(f"加载模板 {template_id} 失败: {e}")

    def reload_templates(self):
        """重新加载所有模板（用于热更新）"""
        self._templates.clear()
        self._load_all_templates()

    def get_template(self, style: str | None = None) -> str:
        """获取指定样式的模板内容"""
        target_style = style or self.style
        if target_style not in self._templates:
            target_style = DEFAULT_TEMPLATE
        return self._templates.get(target_style, "")

    async def render_dynamic(self, payload: RenderPayload, style: str | None = None):
        """
        将渲染数据字典渲染成最终图片。
        这是该类的主要入口方法。
        """
        tmpl = self.get_template(style)
        context = payload.to_template_context()
        width = {"template_1": 700, "template_2": 630, "simple": 640}.get(style or self.style, 630)
        async with self._render_lock:
            try:
                html = await asyncio.to_thread(lambda: self.env.from_string(tmpl).render(**context))
                # With a one-pixel initial viewport a vertical scrollbar would steal
                # card width before the full-page capture, clipping the right edge.
                html = html.replace("</head>", "<style>html{scrollbar-width:none}::-webkit-scrollbar{display:none}</style></head>")
                result = await self.context.render.html2png(
                    html, selector="body", viewport={"width": width, "height": 1},
                    device_scale_factor=1.5, full_page=True, allow_network=True,
                    wait_until="networkidle", render_timeout_ms=45000,
                )
                if not isinstance(result, dict) or not result.get("image_base64"):
                    raise RuntimeError("宿主 HTML 渲染未返回图片；检查 MaiBot 浏览器渲染服务")
                path = self.cache_dir / f"card-{uuid.uuid4().hex}.png"
                data = base64.b64decode(result["image_base64"], validate=True)
                await asyncio.to_thread(path.write_bytes, data)
                if not await asyncio.to_thread(self._validate_image, str(path)):
                    path.unlink(missing_ok=True)
                    raise RuntimeError("渲染结果不是有效图片")
                return str(path)
            except Exception as exc:
                logger.warning("卡片渲染失败，改用文字和原图：%s", type(exc).__name__)
                return None

    @staticmethod
    def _validate_image(img_path: str) -> bool:
        """验证图片文件是否有效可读"""
        try:
            from PIL import Image

            with Image.open(img_path) as img:
                img.verify()
            return True
        except Exception as e:
            logger.warning(f"图片验证失败 {img_path}: {e}")
            return False

    @staticmethod
    def _build_base_payload(item: Dict[str, Any]) -> RenderPayload:
        modules = item.get("modules") if isinstance(item.get("modules"), dict) else {}
        author_module = modules.get("module_author") if isinstance(modules.get("module_author"), dict) else {}
        return RenderPayload(
            banner=image_to_base64(BANNER_PATH),
            name=str(author_module.get("name") or ""),
            avatar=str(author_module.get("face") or ""),
            pendant=str((author_module.get("pendant") or {}).get("image") or ""),
            type=str(item.get("type") or ""),
        )

    def _fill_video_payload(
        self, payload: RenderPayload, item: Dict[str, Any], is_forward: bool
    ) -> RenderPayload:
        modules = item.get("modules") if isinstance(item.get("modules"), dict) else {}
        module = modules.get("module_dynamic") if isinstance(modules.get("module_dynamic"), dict) else {}
        major = module.get("major") if isinstance(module.get("major"), dict) else {}
        archive = major.get("archive") if isinstance(major.get("archive"), dict) else {}
        bv = str(archive.get("bvid") or "")
        cover_url = str(archive.get("cover") or "")
        desc = module.get("desc") or {}

        payload.title = str(archive.get("title") or "")
        payload.image_urls = [cover_url] if cover_url else []
        payload.text = f"投稿了新视频<br>{parse_rich_text(desc, module.get('topic'))}"
        if bv and not is_forward:
            payload.url = f"https://www.bilibili.com/video/{bv}"
        return payload

    def _fill_opus_payload(
        self, payload: RenderPayload, item: Dict[str, Any], is_forward: bool
    ) -> RenderPayload:
        modules = item.get("modules") if isinstance(item.get("modules"), dict) else {}
        module = modules.get("module_dynamic") if isinstance(modules.get("module_dynamic"), dict) else {}
        major = module.get("major") if isinstance(module.get("major"), dict) else {}
        opus = major.get("opus") if isinstance(major.get("opus"), dict) else {}
        summary = opus.get("summary") if isinstance(opus.get("summary"), dict) else module.get("desc")
        summary = summary if isinstance(summary, dict) else {}
        jump_url = str(opus.get("jump_url") or "")

        payload.summary = str(summary.get("text") or "")
        payload.text = parse_rich_text(summary, module.get("topic"))
        payload.title = str(opus.get("title") or "")
        payload.image_urls = [str(pic["url"]) for pic in (opus.get("pics") or [])[:9] if isinstance(pic, dict) and pic.get("url")]
        if not is_forward:
            payload.url = f"https:{jump_url}" if jump_url.startswith("//") else jump_url
        return payload

    @staticmethod
    def _fill_forward_payload(
        payload: RenderPayload, item: Dict[str, Any]
    ) -> RenderPayload:
        modules = item.get("modules") if isinstance(item.get("modules"), dict) else {}
        module = modules.get("module_dynamic") if isinstance(modules.get("module_dynamic"), dict) else {}
        payload.text = parse_rich_text(module.get("desc"), module.get("topic"))
        return payload

    def build_render_data(
        self, item: Dict[str, Any], is_forward: bool = False
    ) -> RenderPayload:
        """
        根据从B站API获取的单个动态项目，构建用于渲染的对象。
        is_forward: 标记是否正在处理转发动态
        """
        payload = self._build_base_payload(item)
        item_type = item.get("type")
        if item_type == "DYNAMIC_TYPE_AV":
            self._fill_video_payload(payload, item, is_forward)
        elif item_type in (
            "DYNAMIC_TYPE_DRAW",
            "DYNAMIC_TYPE_WORD",
            "DYNAMIC_TYPE_ARTICLE",
        ):
            self._fill_opus_payload(payload, item, is_forward)
        elif item_type == "DYNAMIC_TYPE_FORWARD":
            self._fill_forward_payload(payload, item)
        if not is_forward:
            if not payload.url and item.get("id_str"):
                payload.url = f"https://t.bilibili.com/{item['id_str']}"
            if payload.url:
                payload.qrcode = create_qrcode(payload.url)
        return payload
