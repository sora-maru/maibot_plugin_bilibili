import re
from typing import Any, Dict, Optional, Tuple

import aiohttp
from .log import logger
from bilibili_api import Credential, hot, request_settings, search, user, video
from bilibili_api.utils.network import Api


class BiliClient:
    """
    负责所有与 Bilibili API 的交互。
    """

    def __init__(
        self,
        sessdata: Optional[str] = None,
        credential_dict: Optional[Dict[str, Any]] = None,
        proxy: Optional[str] = None,
    ) -> None:
        """
        初始化 Bilibili API 客户端。
        """
        self.proxy = (proxy or "").strip()
        self._apply_proxy()
        self.credential = None
        self.risk_count = 0
        self.last_error_signal = ""
        self.user_names: dict[int, str] = {}
        if credential_dict:
            self.credential = self._build_credential(credential_dict)
        elif sessdata:
            self.credential = self._build_credential({"sessdata": sessdata})
        else:
            logger.warning("未提供 SESSDATA 或 凭据，部分需要登录的API可能无法使用。")

    def _apply_proxy(self) -> None:
        """
        根据当前配置应用全局请求代理。
        """
        try:
            request_settings.set_proxy(self.proxy)
        except Exception as e:
            logger.warning("设置 Bilibili 请求代理失败: %s", type(e).__name__)

    def _build_credential(self, credential_data: Dict[str, Any]) -> Credential:
        """
        构建 Credential，优先尝试携带 proxy 参数，失败时自动回退。
        """
        payload = dict(credential_data)
        if self.proxy:
            payload.setdefault("proxy", self.proxy)
        try:
            return Credential(**payload)
        except TypeError:
            payload.pop("proxy", None)
            return Credential(**payload)

    def set_credential(self, credential_dict: Dict[str, Any]) -> None:
        """
        设置凭据。
        """
        self.credential = self._build_credential(credential_dict)
        self.mark_request_success()

    def get_credential_dict(self) -> Optional[Dict[str, Any]]:
        """
        获取当前凭据的字典形式。
        """
        if not self.credential:
            return None
        return {
            "sessdata": self.credential.sessdata,
            "bili_jct": self.credential.bili_jct,
            "buvid3": self.credential.buvid3,
            "buvid4": self.credential.buvid4,
            "dedeuserid": self.credential.dedeuserid,
            "ac_time_value": self.credential.ac_time_value,
        }

    async def logout(self) -> bool:
        """
        调用 Bilibili 退出登录接口 (login/exit/v2)，在服务端注销 SESSDATA。
        仅清除本地保存的凭据无法使服务端的登录态失效，需调用此接口才能彻底登出。

        Returns:
            bool: 服务端注销是否成功。
        """
        if not self.credential:
            return False
        self._apply_proxy()
        try:
            self.credential.raise_for_no_bili_jct()
            resp = await Api(
                url="https://api.bilibili.com/login/exit/v2",
                method="POST",
                no_csrf=True,
                data={"biliCSRF": self.credential.bili_jct},
                credential=self.credential,
                ignore_code=True,
            ).result
            # 成功时 data 为 {"redirectUrl": ...}；账号未登录 (code -101) 时 data 为 None
            return isinstance(resp, dict) and "redirectUrl" in resp
        except Exception as e:
            logger.error("调用退出登录接口失败: %s", type(e).__name__)
            return False

    def get_user(self, uid: int) -> user.User:
        """
        根据UID获取一个 User 对象。
        """
        return user.User(uid=uid, credential=self.credential)

    @staticmethod
    def _resolve_video_order(
        order: str,
    ) -> search.OrderVideo:
        mapping = {
            "totalrank": search.OrderVideo.TOTALRANK,
            "click": search.OrderVideo.CLICK,
            "pubdate": search.OrderVideo.PUBDATE,
            "dm": search.OrderVideo.DM,
            "stow": search.OrderVideo.STOW,
            "scores": search.OrderVideo.SCORES,
        }
        return mapping.get(order.lower(), search.OrderVideo.TOTALRANK)

    async def get_video_info(self, bvid: str) -> Optional[Dict[str, Any]]:
        """
        获取视频的详细信息和在线观看人数。
        """
        try:
            v = video.Video(bvid=bvid, credential=self.credential)
            info = await v.get_info()
            try:
                online = await v.get_online()
            except Exception:
                online = {"total": "未知"}
            return {"info": info, "online": online}
        except Exception as e:
            self.record_request_error(e)
            logger.error("获取视频信息失败: %s", type(e).__name__)
            return None

    async def get_hot_videos(
        self, pn: int = 1, ps: int = 20
    ) -> Optional[Dict[str, Any]]:
        """
        获取全站热门视频列表。
        """
        try:
            self._apply_proxy()
            return await hot.get_hot_videos(pn=pn, ps=ps)
        except Exception as e:
            self.record_request_error(e)
            logger.error("获取热门视频失败: %s", type(e).__name__)
            return None

    async def search_videos(
        self,
        keyword: str,
        *,
        order: str = "totalrank",
        page: int = 1,
        page_size: int = 20,
        video_zone_type: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        按关键词搜索视频，并按指定排序返回结果。
        """
        try:
            self._apply_proxy()
            order_type = self._resolve_video_order(order)
            return await search.search_by_type(
                keyword=keyword,
                search_type=search.SearchObjectType.VIDEO,
                order_type=order_type,
                page=page,
                page_size=page_size,
                video_zone_type=video_zone_type,
            )
        except Exception as e:
            self.record_request_error(e)
            logger.error("搜索视频失败: %s", type(e).__name__)
            return None

    async def get_latest_dynamics(self, uid: int) -> Optional[Dict[str, Any]]:
        """
        获取用户的最新动态。
        """
        try:
            self._apply_proxy()
            u: user.User = self.get_user(uid)
            result = await u.get_dynamics_new()
            if isinstance(result, dict) and result.get("code") in {412, -352, -412, -101}:
                self.record_request_error(RuntimeError(str(result["code"])))
                return None
            if not isinstance(result, dict):
                self.last_error_signal = ""
                return None
            self.mark_request_success()
            return result
        except Exception as e:
            self.record_request_error(e)
            logger.error("获取用户动态失败 uid=%s: %s", uid, type(e).__name__)
            return None

    async def get_live_info(self, uid: int) -> Optional[Dict[str, Any]]:
        """
        获取用户的直播间信息。
        DEPRECATED: 该方法已弃用，据反馈易引起412错误
        """
        try:
            u: user.User = self.get_user(uid)
            # 上游接口同u.get_user_info，即"https://api.bilibili.com/x/space/wbi/acc/info"，412的诱因
            return await u.get_live_info()
        except Exception as e:
            self.record_request_error(e)
            logger.error("获取直播间信息失败 uid=%s: %s", uid, type(e).__name__)
            return None

    async def get_live_info_by_uids(self, uids: list[int]) -> Optional[Dict[str, Any]]:
        API_CONFIG = {
            "url": "https://api.live.bilibili.com/room/v1/Room/get_status_info_by_uids",
            "method": "GET",
            "verify": False,
            "params": {"uids[]": "list<int>: 主播uid列表"},
            "comment": "通过主播uid列表获取直播间状态信息（是否在直播、房间号等）",
        }
        params: Dict[str, list[int]] = {"uids[]": uids}
        try:
            self._apply_proxy()
            resp = await Api(**API_CONFIG, no_csrf=True).update_params(**params).result
        except Exception as exc:
            self.record_request_error(exc)
            raise
        if isinstance(resp, dict) and resp.get("code") in {412, -352, -412, -101}:
            self.record_request_error(RuntimeError(str(resp["code"])))
            return None
        if not isinstance(resp, dict):
            self.last_error_signal = ""
            return None
        self.mark_request_success()
        return resp

    @staticmethod
    def _risk_signal(exc: Exception) -> str:
        for attribute in ("status", "status_code", "code"):
            value = getattr(exc, attribute, None)
            if str(value) in {"412", "-352", "-412", "-101"}:
                return str(value)
        text = str(exc).lower()
        for code in ("-352", "-412", "-101", "412"):
            if re.search(rf"(?<!\d){re.escape(code)}(?!\d)", text):
                return code
        status = getattr(exc, "status", None) or getattr(exc, "status_code", None)
        return "412" if status == 412 else ""

    def record_request_error(self, exc: Exception) -> bool:
        signal = self._risk_signal(exc)
        if not signal:
            self.last_error_signal = ""
            return False
        self.last_error_signal = signal
        self.risk_count += 1
        return True

    def mark_request_success(self) -> None:
        self.risk_count = 0
        self.last_error_signal = ""

    async def get_user_info(self, uid: int) -> Tuple[Dict[str, Any] | None, str]:
        """
        获取用户的基本信息。
        """
        try:
            u: user.User = self.get_user(uid)
            info = await u.get_user_info()
            if isinstance(info, dict) and info.get("name"):
                self.user_names[uid] = str(info["name"])
                if len(self.user_names) > 1024:
                    self.user_names.pop(next(iter(self.user_names)))
            self.mark_request_success()
            return info, ""
        except Exception as e:
            self.record_request_error(e)
            error = e.args[0] if e.args else None
            if isinstance(error, dict) and error.get("code") == -404:
                logger.warning(f"无法找到用户 (UID: {uid})")
                return None, "啥都木有 (´;ω;`)"
            else:
                logger.error("获取用户信息失败 uid=%s: %s", uid, type(e).__name__)
                return None, f"获取 UP 主信息失败: {type(e).__name__}"

    async def b23_to_bv(self, url: str) -> Optional[str]:
        """
        b23短链转换为原始链接
        """
        headers: Dict[str, str] = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
        }
        async with aiohttp.ClientSession() as session:
            try:
                async with session.get(
                    url=url, headers=headers, allow_redirects=False, timeout=10,
                    proxy=self.proxy or None,
                ) as response:
                    if 300 <= response.status < 400:
                        location_url: str | None = response.headers.get("Location")
                        if location_url:
                            base_url: str = location_url.split("?", 1)[0]
                            return base_url
            except Exception as e:
                logger.error("解析短链接失败: %s", type(e).__name__)
                return url
