# -*- coding: utf-8 -*-
"""
Delta Force (三角洲行动) Per-Match Sync Client via Official WeGame Helper API.

Features:
  - Phone QQ QR login, Phone WeChat QR login, AND PC QQ One-Click Quick Login
    (via official Tencent local ptlogin2 client on localhost.ptlogin2.qq.com:4301+,
    supporting both QQNT keyindex=19 and classic PC QQ/TIM keyindex=9).
  - Live WeGame Pallas RPC endpoints:
      * POST /api/v1/wegame.pallas.dfm.DfmBattle/GetRoleInfo
      * POST /api/v1/wegame.pallas.dfm.DfmBattle/GetBattleList (queue="sol")
  - Multi-stage silent session auto-renewal (captures 8025009 & all auth expiry codes,
    rotates Set-Cookie tickets, renews via saved p_skey, and falls back to silent
    same-account PC QQ renewal if PC QQ is open).
  - Strict Beijing Time (UTC+8) parsing, sync window cutoff enforcement (prevents
    stale last-month matches from leaking into sync), and automatic Peak Tournament
    (纵横巅峰赛, mapId 3931/3932 & gameRule=16) exclusion.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import os
import random
import re
import socket
import ssl
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request


WG_QQ_APPID = "1600001063"
WG_QQ_DAID = "733"
WG_QQ_CALLBACK = "https://www.wegame.com.cn/login/callback.html?t=qq&c=0&a=0"

WG_WX_APPID = "wx911818d5d92affa8"
WG_WX_CALLBACK = "https://www.wegame.com.cn/login/callback.html?t=wx&c=0&a=0"

WG_LOGIN_QQ_URL = "https://www.wegame.com.cn/api/middle/clientapi/auth/login_by_qq"
WG_LOGIN_WX_URL = "https://www.wegame.com.cn/api/middle/clientapi/auth/login_by_wechat"

WG_ROLE_INFO_URL = "https://www.wegame.com.cn/api/v1/wegame.pallas.dfm.DfmBattle/GetRoleInfo"
WG_BATTLE_LIST_URL = "https://www.wegame.com.cn/api/v1/wegame.pallas.dfm.DfmBattle/GetBattleList"
WG_MAP_CONFIG_URL = "https://jsonschema.qpic.cn/f17859b917badfa9a083ad92c9eca90b/558596903da9c0e12df38eee20dcfc36/map"

LOCAL_QQ_PORTS = (4301, 4303, 4305, 4307, 4309, 4300)
BJ_TZ = timezone(timedelta(hours=8))
MIN_VALID_TS_MS = int(datetime(2024, 1, 1, tzinfo=BJ_TZ).timestamp() * 1000)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# Built-in fallback map dictionary (extended automatically at runtime from WG_MAP_CONFIG_URL)
FALLBACK_MAP_TABLE = {
    "2201": "零号大坝-常规",
    "2211": "零号大坝-常规",
    "2202": "零号大坝-机密",
    "2212": "零号大坝-机密",
    "2231": "零号大坝-永夜",
    "2232": "零号大坝-永夜",
    "2233": "零号大坝-永夜",
    "2242": "零号大坝-水淹",
    "2251": "零号大坝-烽火挑战",
    "1901": "长弓溪谷-常规",
    "1911": "长弓溪谷-常规",
    "1902": "长弓溪谷-机密",
    "1912": "长弓溪谷-机密",
    "8101": "巴克什-常规",
    "8102": "巴克什-机密",
    "8103": "巴克什-绝密",
    "8151": "巴克什-烽火挑战",
    "3901": "航天基地-机密",
    "3902": "航天基地-绝密",
    "3951": "航天基地-烽火挑战",
    "8801": "潮汐监狱-适应",
    "8802": "潮汐监狱-适应",
    "8803": "潮汐监狱-绝密",
    "8901": "AZ3-普通",
    "8902": "AZ3-机密",
    "8903": "AZ3-绝密",
    "8921": "AZ3-老科学院",
    "8922": "AZ3-核心反应堆",
    "8923": "AZ3-压水堆",
    "9301": "航天中转站",
    "9302": "蓝水屋电站",
    "9303": "萨米尔庄园",
    "3931": "航天基地-绝密(巅峰赛)",
    "3932": "航天基地-机密(巅峰赛)",
}

# Non-standard tournament & Warfare modes excluded from normal 烽火 24H net profit
PEAK_MAP_IDS = {"3931", "3932"}
PEAK_GAME_RULES = {16}
WARFARE_KEYWORDS = (
    "攻防",
    "占领",
    "团队死斗",
    "钢铁洪流",
    "胜者为王",
    "夺旗突围",
    "箭羽争锋",
    "游刃有余",
    "铁甲雄师",
    "指挥官模式",
    "焦点",
)
AUTH_ERROR_CODES = {
    401,
    10001,
    10002,
    1000001,
    1000002,
    1000003,
    8000101,
    8000102,
    8000103,
    8000104,
    8000105,
    8025009,
}
AUTH_ERROR_KEYWORDS = ("登录", "过期", "失效", "ticket", "login", "auth", "token", "unauth")
PERSISTED_COOKIE_KEYS = (
    "tgp_id",
    "tgp_ticket",
    "tgp_user_type",
    "p_uin",
    "uin",
    "pt2gguin",
    "skey",
    "p_skey",
    "pt4_token",
    "superkey",
    "supertoken",
)


class AuthExpiredError(RuntimeError):
    """Raised when WeGame login session is genuinely expired after silent renewal attempts."""


def is_excluded_mode(map_id="", map_name="", diff="", game_rule=None):
    if str(map_id or "") in PEAK_MAP_IDS:
        return True
    if game_rule is not None:
        try:
            if int(game_rule) in PEAK_GAME_RULES:
                return True
        except (TypeError, ValueError):
            pass
    combined = f"{map_name or ''} {diff or ''}"
    if "巅峰赛" in combined:
        return True
    return any(kw in combined for kw in WARFARE_KEYWORDS)


# Backward-compatible alias
def is_peak_mode(map_id="", map_name="", diff=""):
    return is_excluded_mode(map_id=map_id, map_name=map_name, diff=diff)


def micro_time():
    return int(round(time.time() * 1000))


def mask_uin(uin):
    s = str(uin or "").strip()
    if len(s) <= 4:
        return s
    if len(s) <= 6:
        return s[:2] + "***" + s[-1:]
    return s[:3] + "****" + s[-3:]


def wg_qr_token(qrsig):
    h = 0
    for ch in str(qrsig):
        h += ((h << 5) & 0x7FFFFFFF) + ord(ch)
        h &= 0x7FFFFFFF
    return h & 0x7FFFFFFF


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_SSL_CTX = ssl.create_default_context()
_SSL_CTX.check_hostname = False
_SSL_CTX.verify_mode = ssl.CERT_NONE


def _harvest_cookies(headers, cookie_map):
    if not headers:
        return
    for raw in (headers.get_all("Set-Cookie") or []):
        part = raw.split(";", 1)[0].strip()
        if "=" in part:
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip()
            if k and v:
                cookie_map[k] = v


def _http_raw(method, url, headers=None, json_body=None, form=None, cookie_map=None, timeout=20):
    req_headers = {"User-Agent": USER_AGENT}
    if headers:
        req_headers.update(headers)
    if cookie_map:
        cstr = "; ".join(f"{k}={v}" for k, v in cookie_map.items() if v != "")
        if cstr:
            req_headers["Cookie"] = cstr

    data = None
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers["Content-Type"] = "application/json; charset=utf-8"
    elif form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        req_headers["Content-Type"] = "application/x-www-form-urlencoded"

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    opener = urllib.request.build_opener(
        _NoRedirectHandler(),
        urllib.request.HTTPSHandler(context=_SSL_CTX),
    )
    try:
        resp = opener.open(req, timeout=timeout)
        status = resp.getcode()
        resp_headers = resp.headers
        body = resp.read()
    except urllib.error.HTTPError as he:
        status = he.code
        resp_headers = he.headers
        body = he.read() if he.fp else b""

    if cookie_map is not None:
        _harvest_cookies(resp_headers, cookie_map)
    return status, resp_headers, body


def _parse_int(val, default=0):
    if val is None:
        return default
    try:
        s = str(val).replace(",", "").strip()
        if not s:
            return default
        return int(round(float(s)))
    except Exception:
        return default


def _parse_wegame_time_ms(item):
    """
    Determine exact match END timestamp in ms from WeGame sol item.
    Always parses WeGame dtEventTime strings in explicit Beijing Time (UTC+8),
    cross-checks against startTime + gameTime, and rejects invalid timestamps.
    """
    now_ms = int(time.time() * 1000)
    max_valid_ms = now_ms + 10 * 60 * 1000

    dt_ms = None
    dt_raw = item.get("dtEventTime")
    if dt_raw:
        s = str(dt_raw).strip()
        if s.isdigit():
            num = int(s)
            dt_ms = num * 1000 if num < 10_000_000_000 else num
        else:
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
                try:
                    dt_obj = datetime.strptime(s[:19], fmt).replace(tzinfo=BJ_TZ)
                    dt_ms = int(dt_obj.timestamp() * 1000)
                    break
                except ValueError:
                    continue

    st = _parse_int(item.get("startTime"), 0)
    gt = max(0, _parse_int(item.get("gameTime"), 0))
    st_ms = None
    if st > 0:
        end_sec = st + gt
        st_ms = end_sec * 1000 if end_sec < 10_000_000_000 else end_sec

    if dt_ms is not None and MIN_VALID_TS_MS <= dt_ms <= max_valid_ms:
        return dt_ms
    if st_ms is not None and MIN_VALID_TS_MS <= st_ms <= max_valid_ms:
        return st_ms
    return None


def _split_map_name(raw_name, map_id):
    if not raw_name:
        return f"地图#{map_id}" if map_id else "未知地图", ""
    if "-" in raw_name:
        parts = raw_name.split("-", 1)
        return parts[0].strip(), parts[1].strip()
    return raw_name.strip(), ""


def normalize_wegame_sol_record(item, map_dict=None):
    """Convert raw WeGame DfmBattle/GetBattleList `sols` item to unified local record."""
    if not isinstance(item, dict):
        return None
    map_id = str(item.get("mapId") if item.get("mapId") is not None else (item.get("map_id") or ""))
    if map_id == "80":
        return None  # WeGame itself filters mapId === 80 (tutorial/practice)

    t_ms = _parse_wegame_time_ms(item)
    if not t_ms:
        return None

    lookup = map_dict if map_dict else FALLBACK_MAP_TABLE
    raw_map_name = lookup.get(map_id) or FALLBACK_MAP_TABLE.get(map_id) or ""
    game_rule = item.get("gameRule")
    if is_excluded_mode(map_id=map_id, map_name=raw_map_name, game_rule=game_rule):
        return None  # Exclude 纵横巅峰赛 & non-extraction Warfare modes
    map_name, diff = _split_map_name(raw_map_name, map_id)

    # In WeGame detail.Dp24pZkH.js: t.gameResult === 0 ? "撤离成功" : "撤离失败"
    game_result = _parse_int(item.get("gameResult"), 1)
    extract = (game_result == 0)

    # Carryout value: use gainedPrice whenever present (even "0"); only fallback to collectionPrice if absent
    raw_gained = item.get("gainedPrice")
    if raw_gained is not None and str(raw_gained).strip() != "":
        carry_val = max(0, _parse_int(raw_gained, 0))
    else:
        carry_val = max(0, _parse_int(item.get("collectionPrice"), 0))

    # Official Net Profit / Loss: t.ProfitLoss
    raw_pl = item.get("ProfitLoss")
    if raw_pl is None:
        raw_pl = item.get("profitLoss")
    if raw_pl is None:
        raw_pl = item.get("profit_loss")
    if raw_pl is not None and str(raw_pl).strip() != "":
        net_profit = _parse_int(raw_pl, 0)
        source = "wegame"
    else:
        net_profit = carry_val if extract else 0
        source = "wegame_est"

    room_id = str(item.get("roomId") or item.get("room_id") or "")
    rec_id = f"wg_{room_id}" if room_id else f"wg_{int(t_ms // 1000)}_{map_id}_{carry_val}_{net_profit}"

    duration_s = _parse_int(item.get("gameTime"), 0)
    kills = _parse_int(item.get("killPlayer"), 0)
    note_parts = []
    if kills > 0:
        note_parts.append(f"击杀干员 {kills}")
    if duration_s > 0:
        note_parts.append(f"时长 {duration_s // 60} 分")

    return {
        "id": rec_id,
        "roomId": room_id,
        "source": source,
        "t": t_ms,
        "dtEventTime": str(item.get("dtEventTime") or ""),
        "mapId": map_id,
        "gameRule": _parse_int(game_rule, 4),
        "map": map_name,
        "diff": diff,
        "extract": extract,
        "reasonText": "撤离成功" if extract else "撤离失败",
        "finalPrice": carry_val,
        "netProfit": net_profit,
        "durationS": duration_s,
        "killsPlayer": kills,
        "note": " · ".join(note_parts),
    }


def _find_open_local_qq_ports():
    """Fast parallel TCP check on Tencent's documented local QQ quick-login ports."""
    def _probe(port):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.25):
                return port
        except OSError:
            return None

    with ThreadPoolExecutor(max_workers=len(LOCAL_QQ_PORTS)) as pool:
        results = list(pool.map(_probe, LOCAL_QQ_PORTS))
    return [p for p in results if p is not None]


def _is_auth_error(http_status, err_code, err_msg):
    if http_status in (401, 403):
        return True
    if err_code in AUTH_ERROR_CODES:
        return True
    low = str(err_msg or "").lower()
    return any(kw in low for kw in AUTH_ERROR_KEYWORDS)


class DeltaAccountClient:
    """WeGame QQ Quick Login / QQ QR / WeChat QR + live WeGame DfmBattle per-match sync."""

    def __init__(self, data_dir):
        self.token_file = os.path.join(data_dir, ".account_token.json")
        self.lock = threading.RLock()
        self.cred = None
        self.diagnostics = []
        self.map_dict = dict(FALLBACK_MAP_TABLE)
        self._maps_loaded = False

        # QQ QR state
        self.qq_cookies = {}
        self.qq_qrsig = ""
        self.qq_login_sig = ""
        self.qq_qr_at = 0.0
        self.qq_state = "idle"
        self.qq_msg = ""

        # PC QQ Quick Login state
        self.qq_quick_cookies = {}
        self.qq_quick_local_tk = ""
        self.qq_quick_scheme = "https"
        self.qq_quick_port = 4301
        self.qq_quick_accounts = {}
        self.qq_quick_at = 0.0

        # WeChat QR state
        self.wx_uuid = ""
        self.wx_qr_at = 0.0
        self.wx_state = "idle"
        self.wx_msg = ""

        self._load_cred()

    def _log(self, msg):
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        self.diagnostics.append(line)
        if len(self.diagnostics) > 60:
            self.diagnostics = self.diagnostics[-60:]

    def _ensure_maps_loaded(self):
        if self._maps_loaded:
            return
        try:
            st, _, body = _http_raw("GET", WG_MAP_CONFIG_URL, timeout=10)
            if st == 200:
                cfg = json.loads(body.decode("utf-8", "replace"))
                loaded = 0
                for d in (cfg.get("mapDetail") or []):
                    mid = str(d.get("id") or "")
                    name = str(d.get("name") or "").strip()
                    if mid and name:
                        self.map_dict[mid] = name
                        loaded += 1
                if loaded > 0:
                    self._maps_loaded = True
                    self._log(f"已同步官方地图表 ({len(self.map_dict)} 张)")
        except Exception as e:
            self._log(f"加载在线地图表暂跳过（下次同步重试），先用内置表: {e}")

    def _load_cred(self):
        if os.path.exists(self.token_file):
            try:
                with open(self.token_file, "r", encoding="utf-8") as f:
                    cred = json.load(f)
                if cred.get("provider") == "wegame" and cred.get("tgp_id") and cred.get("tgp_ticket"):
                    self.cred = cred
                    self._log(f"已载入本地 WeGame 登录态 ({cred.get('characName') or cred.get('nickname') or cred['tgp_id']})")
            except Exception as e:
                self._log(f"读取本地凭证失败: {e}")

    def _save_cred(self):
        if not self.cred:
            return
        os.makedirs(os.path.dirname(self.token_file), exist_ok=True)
        tmp = self.token_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.cred, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.token_file)

    def logout(self):
        with self.lock:
            self.cred = None
            self.qq_cookies = {}
            self.qq_qrsig = ""
            self.qq_state = "idle"
            self.qq_quick_cookies = {}
            self.qq_quick_local_tk = ""
            self.qq_quick_accounts = {}
            self.wx_uuid = ""
            self.wx_state = "idle"
            try:
                if os.path.exists(self.token_file):
                    os.remove(self.token_file)
            except OSError:
                pass
            self._log("已退出账号并清除本地凭证")

    def status(self):
        with self.lock:
            if self.cred and self.cred.get("tgp_id") and self.cred.get("tgp_ticket"):
                oid = str(self.cred.get("openid") or self.cred.get("tgp_id") or "")
                masked = (oid[:6] + "****") if len(oid) > 6 else oid
                return {
                    "logged": True,
                    "acctype": "wx" if self.cred.get("account_type") == 2 else "qc",
                    "openidMask": masked,
                    "nickname": self.cred.get("nickname", ""),
                    "characName": self.cred.get("characName", ""),
                    "diagnostics": self.diagnostics[-18:],
                }
            return {
                "logged": False,
                "diagnostics": self.diagnostics[-18:],
            }

    # ==================== PC QQ One-Click Quick Login ====================

    def _fetch_local_qq_session(self):
        """
        Obtain pt_local_token from WeGame xlogin and query logged-in PC QQ accounts
        from Tencent's local ptlogin2 endpoint (localhost.ptlogin2.qq.com:4301+).
        Returns (cookies, pt_local_tk, scheme, port, raw_accounts).
        """
        open_ports = _find_open_local_qq_ports()
        if not open_ports:
            return {}, "", "", 0, []

        cookies = {}
        xlogin_url = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin?" + urllib.parse.urlencode(
            {
                "s_url": WG_QQ_CALLBACK,
                "appid": WG_QQ_APPID,
                "daid": WG_QQ_DAID,
                "style": "40",
                "pt_no_auth": "0",
                "target": "self",
            }
        )
        st1, _, _ = _http_raw("GET", xlogin_url, cookie_map=cookies, timeout=12)
        pt_local_tk = cookies.get("pt_local_token") or ""
        if st1 != 200 or not pt_local_tk:
            raise RuntimeError(f"初始化 QQ 快捷登录令牌失败 (HTTP {st1})")

        for port in open_ports:
            for scheme in ("https", "http"):
                url = f"{scheme}://localhost.ptlogin2.qq.com:{port}/pt_get_uins?" + urllib.parse.urlencode(
                    {
                        "callback": "ptui_getuins_CB",
                        "r": f"{random.random():.16f}",
                        "pt_local_tk": pt_local_tk,
                    }
                )
                try:
                    st2, _, body = _http_raw(
                        "GET",
                        url,
                        headers={"Referer": "https://xui.ptlogin2.qq.com/"},
                        cookie_map=cookies,
                        timeout=2.5,
                    )
                    if st2 != 200:
                        continue
                    text = body.decode("utf-8", "replace")
                    m = re.search(r"var_sso_uin_list\s*=\s*(\[[\s\S]*?\])\s*;", text)
                    if not m:
                        continue
                    raw_list = json.loads(m.group(1))
                    if isinstance(raw_list, list):
                        return cookies, pt_local_tk, scheme, port, raw_list
                except Exception:
                    continue

        return cookies, pt_local_tk, "", 0, []

    def qq_quick_detect(self):
        with self.lock:
            try:
                cookies, tk, scheme, port, raw_list = self._fetch_local_qq_session()
            except Exception as e:
                self._log(f"检测本机 PC QQ 失败: {e}")
                return {"available": False, "accounts": [], "msg": str(e)}

            if not raw_list:
                self.qq_quick_accounts = {}
                return {
                    "available": False,
                    "accounts": [],
                    "msg": "未检测到本机运行中的电脑 QQ，请先登录电脑版 QQ 后重试，或切换为扫码登录",
                }

            accounts_out = []
            acc_map = {}
            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                uin_str = str(item.get("uin") or item.get("account") or "").strip()
                if not uin_str or not uin_str.isdigit():
                    continue
                nick = str(item.get("nickname") or "").strip() or f"QQ {mask_uin(uin_str)}"
                acc_map[uin_str] = {"uin": uin_str, "nickname": nick}
                accounts_out.append(
                    {
                        "uin": uin_str,
                        "uinMask": mask_uin(uin_str),
                        "nickname": nick,
                        "avatar": f"https://q1.qlogo.cn/g?b=qq&nk={uin_str}&s=100",
                    }
                )

            self.qq_quick_cookies = cookies
            self.qq_quick_local_tk = tk
            self.qq_quick_scheme = scheme
            self.qq_quick_port = port
            self.qq_quick_accounts = acc_map
            self.qq_quick_at = time.time()
            self._log(f"检测到本机已登录 PC QQ ({len(accounts_out)} 个账号, 端口 {port})")
            return {
                "available": bool(accounts_out),
                "accounts": accounts_out,
                "msg": f"检测到 {len(accounts_out)} 个本机已登录 QQ 账号",
            }

    def _qq_quick_exchange_to_check_sig(self, uin_str, cookies, pt_local_tk, scheme, port):
        """
        Obtain local clientkey via pt_get_st and exchange it via ssl.ptlogin2.qq.com/jump
        for a WeGame check_sig URL. Tries keyindex=19 (QQNT) first, then keyindex=9 (classic QQ/TIM).
        """
        qck = dict(cookies)
        st_url = f"{scheme}://localhost.ptlogin2.qq.com:{port}/pt_get_st?" + urllib.parse.urlencode(
            {
                "clientuin": uin_str,
                "callback": "ptui_getst_CB",
                "r": f"{random.random():.16f}",
                "pt_local_tk": pt_local_tk,
            }
        )
        st_k, _, _ = _http_raw(
            "GET",
            st_url,
            headers={"Referer": "https://xui.ptlogin2.qq.com/"},
            cookie_map=qck,
            timeout=3,
        )
        if st_k != 200 or not qck.get("clientkey"):
            raise RuntimeError("未能从本机 QQ 获取快捷登录票据，请确认电脑 QQ 处于在线状态")

        last_err = ""
        for keyindex in ("19", "9"):
            jck = dict(qck)
            jump_url = "https://ssl.ptlogin2.qq.com/jump?" + urllib.parse.urlencode(
                {
                    "clientuin": uin_str,
                    "keyindex": keyindex,
                    "pt_aid": WG_QQ_APPID,
                    "daid": WG_QQ_DAID,
                    "u1": WG_QQ_CALLBACK,
                    "pt_local_tk": pt_local_tk,
                    "pt_3rd_aid": "0",
                    "ptopt": "1",
                    "style": "40",
                }
            )
            st_j, hdr_j, body_j = _http_raw(
                "GET",
                jump_url,
                headers={"Referer": "https://xui.ptlogin2.qq.com/"},
                cookie_map=jck,
                timeout=15,
            )
            loc_j = hdr_j.get("Location") if hdr_j else None
            txt_j = body_j.decode("utf-8", "replace")
            m_cb = re.search(r"ptui_qlogin_CB\s*\(\s*'(\d+)'\s*,\s*'([^']*)'\s*,\s*'([^']*)'\s*\)", txt_j)
            cb_code = m_cb.group(1) if m_cb else None
            cb_url = m_cb.group(2) if m_cb else ""
            cb_msg = m_cb.group(3) if m_cb else ""

            next_url = (cb_url if cb_code == "0" else "") or (loc_j if st_j in (301, 302, 303, 307, 308) else "")
            if next_url:
                return next_url, jck
            last_err = cb_msg or f"HTTP {st_j} code={cb_code}"

        raise RuntimeError(f"QQ 快捷登录跳转校验失败: {last_err}")

    def qq_quick_login(self, uin):
        uin_str = str(uin or "").strip()
        if not uin_str or not uin_str.isdigit():
            raise RuntimeError("请选择有效的本机 QQ 账号")

        with self.lock:
            # Refresh local pt_local_token if stale or missing
            if (
                not self.qq_quick_local_tk
                or not self.qq_quick_port
                or (time.time() - self.qq_quick_at > 90)
                or (uin_str not in self.qq_quick_accounts)
            ):
                detected = self.qq_quick_detect()
                if not detected.get("available"):
                    raise RuntimeError(detected.get("msg") or "未检测到本机 QQ")

            acc = self.qq_quick_accounts.get(uin_str)
            if not acc:
                raise RuntimeError("所选 QQ 账号当前未在电脑端登录，请点击重新检测")

            nickname = acc.get("nickname") or ""
            self._log(f"正在通过 PC QQ 快捷登录 ({nickname or mask_uin(uin_str)})…")
            check_sig_url, jck = self._qq_quick_exchange_to_check_sig(
                uin_str,
                self.qq_quick_cookies,
                self.qq_quick_local_tk,
                self.qq_quick_scheme,
                self.qq_quick_port,
            )
            self._wegame_complete_qq(check_sig_url, nickname=nickname, base_cookies=jck)
            return {
                "state": "confirmed",
                "msg": "QQ 快捷登录成功",
                "nickname": nickname,
                "characName": (self.cred or {}).get("characName", ""),
            }

    # ==================== WeGame QQ QR Login ====================

    def qq_get_qrcode(self):
        with self.lock:
            cookies = {}
            xlogin_url = "https://xui.ptlogin2.qq.com/cgi-bin/xlogin?" + urllib.parse.urlencode(
                {
                    "s_url": WG_QQ_CALLBACK,
                    "appid": WG_QQ_APPID,
                    "daid": WG_QQ_DAID,
                    "style": "20",
                    "pt_no_auth": "0",
                    "target": "self",
                    "hide_close_icon": "1",
                    "hide_border": "1",
                }
            )
            st1, _, _ = _http_raw("GET", xlogin_url, cookie_map=cookies, timeout=15)
            if st1 != 200 or not cookies.get("pt_login_sig"):
                raise RuntimeError(f"初始化 WeGame QQ 登录页失败 (HTTP {st1})")

            qr_url = "https://xui.ptlogin2.qq.com/ssl/ptqrshow?" + urllib.parse.urlencode(
                {
                    "appid": WG_QQ_APPID,
                    "e": "2",
                    "l": "M",
                    "s": "3",
                    "d": "72",
                    "v": "4",
                    "t": f"{random.random():.16f}",
                    "daid": WG_QQ_DAID,
                    "pt_3rd_aid": "0",
                    "u1": WG_QQ_CALLBACK,
                }
            )
            st2, _, img = _http_raw(
                "GET",
                qr_url,
                headers={"Referer": "https://xui.ptlogin2.qq.com/"},
                cookie_map=cookies,
                timeout=15,
            )
            if st2 != 200 or not cookies.get("qrsig"):
                raise RuntimeError(f"获取 QQ 二维码失败 (HTTP {st2})")

            self.qq_cookies = cookies
            self.qq_qrsig = cookies["qrsig"]
            self.qq_login_sig = cookies["pt_login_sig"]
            self.qq_qr_at = time.time()
            self.qq_state = "waiting"
            self.qq_msg = "请使用手机 QQ 扫描二维码"
            self._log("已生成 QQ 扫码二维码 (WeGame 通道)")
            return img

    def qq_poll(self):
        with self.lock:
            if not self.qq_qrsig:
                return {"state": "idle", "msg": "请先获取二维码"}
            if time.time() - self.qq_qr_at > 180:
                self.qq_state = "expired"
                self.qq_msg = "二维码已过期，请点击刷新"
                return {"state": "expired", "msg": self.qq_msg}

            poll_url = "https://xui.ptlogin2.qq.com/ssl/ptqrlogin?" + urllib.parse.urlencode(
                {
                    "u1": WG_QQ_CALLBACK,
                    "ptqrtoken": str(wg_qr_token(self.qq_qrsig)),
                    "ptredirect": "0",
                    "h": "1",
                    "t": "1",
                    "g": "1",
                    "from_ui": "1",
                    "ptlang": "2052",
                    "action": f"0-0-{micro_time()}",
                    "js_ver": "25051315",
                    "js_type": "1",
                    "login_sig": self.qq_login_sig,
                    "pt_uistyle": "40",
                    "aid": WG_QQ_APPID,
                    "daid": WG_QQ_DAID,
                    "o1vId": "3f7262f28e2853a1549dbdd4f0008b0f",
                    "pt_js_version": "9fce2a54",
                }
            )
            try:
                _, _, body = _http_raw(
                    "GET",
                    poll_url,
                    headers={"Referer": "https://xui.ptlogin2.qq.com/"},
                    cookie_map=self.qq_cookies,
                    timeout=15,
                )
                text = body.decode("utf-8", "replace")
            except Exception as e:
                return {"state": self.qq_state, "msg": f"轮询网络异常: {e}"}

            m = re.search(
                r"ptuiCB\s*\(\s*'(.*?)'\s*,\s*'(.*?)'\s*,\s*'(.*?)'\s*,\s*'(.*?)'\s*,\s*'(.*?)'\s*,\s*'(.*?)'\s*\)",
                text,
            )
            if not m:
                return {"state": "error", "msg": f"状态解析失败: {text[:100]}"}

            code, q_url, msg, nickname = m.group(1), m.group(3), m.group(5), m.group(6)
            if code == "66":
                self.qq_state, self.qq_msg = "waiting", "等待手机 QQ 扫码…"
                return {"state": "waiting", "msg": self.qq_msg}
            if code == "67":
                self.qq_state, self.qq_msg = "scanned", "已扫码，请在手机 QQ 点击「确认登录」"
                return {"state": "scanned", "msg": self.qq_msg}
            if code == "65":
                self.qq_state, self.qq_msg = "expired", "二维码已失效，请刷新"
                return {"state": "expired", "msg": self.qq_msg}
            if code in ("68", "86"):
                self.qq_state, self.qq_msg = "refused", msg or "已在手机端取消登录"
                return {"state": "refused", "msg": self.qq_msg}
            if code != "0":
                self.qq_state, self.qq_msg = "error", msg or f"登录状态码异常 ({code})"
                return {"state": "error", "msg": self.qq_msg}

            self._log(f"QQ 扫码确认成功 (昵称: {nickname or '未知'})，正在登录 WeGame 通道…")
            try:
                self._wegame_complete_qq(q_url, nickname)
                self.qq_state, self.qq_msg = "confirmed", "登录成功"
                return {"state": "confirmed", "msg": "登录成功", "nickname": nickname}
            except Exception as e:
                self._log(f"WeGame QQ 登录换取失败: {e}\n{traceback.format_exc()}")
                self.qq_state, self.qq_msg = "error", str(e)
                return {"state": "error", "msg": str(e)}

    def _wegame_exchange_qq_cookies(self, cookies, uin_hint=""):
        p_skey = cookies.get("p_skey") or cookies.get("skey") or ""
        raw_uin = cookies.get("uin") or cookies.get("p_uin") or uin_hint or ""
        if not p_skey or not raw_uin:
            raise RuntimeError("未能获取 QQ 登录票据 (p_skey/uin)，请重试")

        uin_no_o = raw_uin.lstrip("oO")
        uin_candidates = []
        stripped = uin_no_o.lstrip("0")
        if stripped:
            uin_candidates.append(stripped)
        if uin_no_o and uin_no_o not in uin_candidates:
            uin_candidates.append(uin_no_o)

        sigs = []
        for s in (cookies.get("p_skey"), cookies.get("skey")):
            if s and s not in sigs:
                sigs.append(s)

        last_err = ""
        for sig_val in sigs:
            for uin_val in uin_candidates:
                req_cookies = {k: v for k, v in cookies.items() if k != "tgp_ticket"}
                st, _, body = _http_raw(
                    "POST",
                    WG_LOGIN_QQ_URL,
                    headers={
                        "Referer": WG_QQ_CALLBACK,
                        "Origin": "https://www.wegame.com.cn",
                    },
                    json_body={
                        "clienttype": "1000005",
                        "mappid": "10001",
                        "mcode": "",
                        "config_params": {"lang_type": 0},
                        "login_info": {
                            "qq_info_type": 6,
                            "uin": uin_val,
                            "sig": sig_val,
                        },
                    },
                    cookie_map=req_cookies,
                    timeout=20,
                )
                resp = json.loads(body.decode("utf-8", "replace"))
                d = resp.get("data") or {}
                inner_err = int(d.get("error_code", 0) or 0)
                if int(resp.get("code", -1)) == 0 and inner_err == 0:
                    tgp_id = str(d.get("user_id") or req_cookies.get("tgp_id") or "")
                    tgp_ticket = str(d.get("wt") or req_cookies.get("tgp_ticket") or "")
                    if tgp_id and tgp_ticket:
                        return tgp_id, tgp_ticket, req_cookies
                last_err = (
                    f"HTTP {st} code={resp.get('code')} err={inner_err} "
                    f"msg={d.get('errmsg') or d.get('error_message') or resp.get('msg') or resp}"
                )
                self._log(f"login_by_qq (uin={mask_uin(uin_val)}) 返回: {last_err}")

        raise RuntimeError(f"WeGame QQ 鉴权失败: {last_err}")

    def _wegame_complete_qq(self, check_sig_url, nickname="", base_cookies=None):
        cookies = dict(base_cookies if base_cookies is not None else self.qq_cookies)
        cur_url = check_sig_url
        for hop in range(4):
            st, hdrs, _ = _http_raw(
                "GET",
                cur_url,
                headers={"Referer": "https://xui.ptlogin2.qq.com/"},
                cookie_map=cookies,
                timeout=20,
            )
            self._log(f"WeGame check_sig hop {hop + 1}: HTTP {st}, keys={sorted(cookies.keys())}")
            if cookies.get("p_skey") and (cookies.get("uin") or cookies.get("p_uin")):
                break
            loc = hdrs.get("Location") if hdrs else None
            if st in (301, 302, 303, 307, 308) and loc:
                cur_url = urllib.parse.urljoin(cur_url, loc)
            else:
                break

        um = re.search(r"uin=([^&]+)", check_sig_url)
        uin_hint = um.group(1) if um else ""
        tgp_id, tgp_ticket, wg_cookies = self._wegame_exchange_qq_cookies(cookies, uin_hint=uin_hint)

        self.cred = {
            "provider": "wegame",
            "account_type": 1,
            "tgp_id": tgp_id,
            "tgp_ticket": tgp_ticket,
            "extra_cookies": {
                k: v for k, v in wg_cookies.items()
                if k in PERSISTED_COOKIE_KEYS and v
            },
            "nickname": nickname,
            "characName": "",
            "openid": "",
            "area": 36,
            "refreshedAt": int(time.time()),
        }
        self._log(f"WeGame QQ 登录成功 (tgp_id={tgp_id})")
        self._load_role_info()
        self._save_cred()

    # ==================== WeGame WeChat QR Login ====================

    def wx_get_qrcode(self):
        with self.lock:
            url = "https://open.weixin.qq.com/connect/qrconnect?" + urllib.parse.urlencode(
                {
                    "appid": WG_WX_APPID,
                    "scope": "snsapi_login",
                    "redirect_uri": WG_WX_CALLBACK,
                    "state": "1",
                    "login_type": "jssdk",
                    "self_redirect": "true",
                    "ts": str(micro_time()),
                    "style": "black",
                }
            )
            st, _, body = _http_raw("GET", url, headers={"Referer": "https://www.wegame.com.cn/"}, timeout=15)
            html = body.decode("utf-8", "replace")
            m = re.search(r"/connect/qrcode/[A-Za-z0-9_-]+", html)
            if st != 200 or not m:
                raise RuntimeError(f"获取微信二维码失败 (HTTP {st})")

            qr_path = m.group(0)
            uuid_str = qr_path[len("/connect/qrcode/"):]
            st_img, _, img = _http_raw("GET", "https://open.weixin.qq.com" + qr_path, timeout=15)
            if st_img != 200 or len(img) < 200:
                raise RuntimeError("下载微信二维码图片失败")

            self.wx_uuid = uuid_str
            self.wx_qr_at = time.time()
            self.wx_state = "waiting"
            self.wx_msg = "请使用手机微信扫描二维码"
            self._log(f"已生成微信扫码二维码 (WeGame 通道, {uuid_str[:8]}…)")
            return img

    def wx_poll(self):
        with self.lock:
            if not self.wx_uuid:
                return {"state": "idle", "msg": "请先获取微信二维码"}
            if time.time() - self.wx_qr_at > 240:
                self.wx_state = "expired"
                self.wx_msg = "微信二维码已过期，请刷新"
                return {"state": "expired", "msg": self.wx_msg}

            url = "https://lp.open.weixin.qq.com/connect/l/qrconnect?" + urllib.parse.urlencode(
                {"uuid": self.wx_uuid, "_": str(micro_time())}
            )
            try:
                _, _, body = _http_raw("GET", url, timeout=20)
                text = body.decode("utf-8", "replace")
            except Exception as e:
                return {"state": self.wx_state, "msg": f"等待微信扫码… ({e})"}

            em = re.search(r"wx_errcode=(\d+);", text)
            cm = re.search(r"wx_code='([^']*)';", text)
            errcode = int(em.group(1)) if em else None
            wxcode = cm.group(1) if cm else ""

            if errcode == 408:
                self.wx_state, self.wx_msg = "waiting", "等待手机微信扫码…"
                return {"state": "waiting", "msg": self.wx_msg}
            if errcode == 404:
                self.wx_state, self.wx_msg = "scanned", "已扫码，请在手机微信点击「确认登录」"
                return {"state": "scanned", "msg": self.wx_msg}
            if errcode == 402:
                self.wx_state, self.wx_msg = "expired", "二维码已超时，请刷新"
                return {"state": "expired", "msg": self.wx_msg}
            if errcode == 403:
                self.wx_state, self.wx_msg = "refused", "已在手机端拒绝登录"
                return {"state": "refused", "msg": self.wx_msg}
            if errcode == 405 and wxcode:
                self._log("微信扫码确认成功，正在登录 WeGame 通道…")
                try:
                    self._wegame_complete_wx(wxcode)
                    self.wx_state, self.wx_msg = "confirmed", "微信登录成功"
                    return {"state": "confirmed", "msg": "微信登录成功"}
                except Exception as e:
                    self._log(f"WeGame 微信登录失败: {e}")
                    self.wx_state, self.wx_msg = "error", str(e)
                    return {"state": "error", "msg": str(e)}

            return {"state": self.wx_state, "msg": f"微信状态 ({errcode})"}

    def _wegame_complete_wx(self, wxcode):
        wg_cookies = {}
        st, _, body = _http_raw(
            "POST",
            WG_LOGIN_WX_URL,
            headers={
                "Referer": "https://www.wegame.com.cn/login/callback.html",
                "Origin": "https://www.wegame.com.cn",
            },
            json_body={
                "clienttype": "1000005",
                "mappid": "10001",
                "mcode": "",
                "config_params": {"lang_type": 0},
                "login_info": {
                    "wx_info_type": 1,
                    "appid": WG_WX_APPID,
                    "code": wxcode,
                },
            },
            cookie_map=wg_cookies,
            timeout=20,
        )
        resp = json.loads(body.decode("utf-8", "replace"))
        d = resp.get("data") or {}
        if int(resp.get("code", -1)) != 0 or int(d.get("error_code", 0) or 0) != 0:
            raise RuntimeError(f"WeGame 微信鉴权失败 (HTTP {st}): {d.get('errmsg') or resp.get('msg') or resp}")

        tgp_id = str(wg_cookies.get("tgp_id") or d.get("user_id") or "")
        tgp_ticket = str(wg_cookies.get("tgp_ticket") or d.get("wt") or "")
        if not tgp_id or not tgp_ticket:
            raise RuntimeError("微信登录后未获取到 tgp_id / tgp_ticket")

        wg_cookies["tgp_id"] = tgp_id
        wg_cookies["tgp_ticket"] = tgp_ticket
        wg_cookies.setdefault("tgp_user_type", "1")

        self.cred = {
            "provider": "wegame",
            "account_type": 2,
            "tgp_id": tgp_id,
            "tgp_ticket": tgp_ticket,
            "extra_cookies": wg_cookies,
            "nickname": "微信干员",
            "characName": "",
            "openid": "",
            "area": 36,
            "refreshedAt": int(time.time()),
        }
        self._log(f"WeGame 微信登录成功 (tgp_id={tgp_id})")
        self._load_role_info()
        self._save_cred()

    # ==================== WeGame Pallas DfmBattle API ====================

    def _pallas_cookies(self):
        with self.lock:
            if not self.cred:
                raise AuthExpiredError("请先登录 QQ 或微信账号")
            ck = dict(self.cred.get("extra_cookies") or {})
            ck["tgp_id"] = str(self.cred["tgp_id"])
            ck["tgp_ticket"] = str(self.cred["tgp_ticket"])
            if self.cred.get("account_type") == 2:
                ck.setdefault("tgp_user_type", "1")
            return ck

    def _try_refresh_via_local_qq(self, saved_uin_digits):
        """
        Stage 2 silent renewal: if saved p_skey itself has expired AND the same QQ account
        is currently logged in on local PC QQ, silently obtain a fresh p_skey + tgp_ticket.
        """
        if not saved_uin_digits:
            return False
        try:
            cookies, tk, scheme, port, raw_list = self._fetch_local_qq_session()
            if not raw_list or not port:
                return False
            matched = None
            for item in raw_list:
                u = str(item.get("uin") or item.get("account") or "").strip().lstrip("0")
                if u and u == saved_uin_digits:
                    matched = str(item.get("uin") or item.get("account") or "").strip()
                    break
            if not matched:
                return False

            check_sig_url, jck = self._qq_quick_exchange_to_check_sig(matched, cookies, tk, scheme, port)
            cur_url = check_sig_url
            for _hop in range(4):
                st, hdrs, _ = _http_raw(
                    "GET",
                    cur_url,
                    headers={"Referer": "https://xui.ptlogin2.qq.com/"},
                    cookie_map=jck,
                    timeout=15,
                )
                if jck.get("p_skey") and (jck.get("uin") or jck.get("p_uin")):
                    break
                loc = hdrs.get("Location") if hdrs else None
                if st in (301, 302, 303, 307, 308) and loc:
                    cur_url = urllib.parse.urljoin(cur_url, loc)
                else:
                    break

            new_id, new_tk, wg_cookies = self._wegame_exchange_qq_cookies(jck, uin_hint=matched)
            self.cred["tgp_id"] = new_id
            self.cred["tgp_ticket"] = new_tk
            self.cred["refreshedAt"] = int(time.time())
            extra = dict(self.cred.get("extra_cookies") or {})
            for k in PERSISTED_COOKIE_KEYS:
                if wg_cookies.get(k):
                    extra[k] = wg_cookies[k]
            self.cred["extra_cookies"] = extra
            self._save_cred()
            self._log("已通过本机 PC QQ 自动静默续期 WeGame 登录态（无需重新登录）")
            return True
        except Exception as e:
            self._log(f"本机 PC QQ 静默续期跳过: {e}")
            return False

    def _try_refresh_wegame_ticket(self):
        """
        Multi-stage silent WeGame ticket renewal when tgp_ticket expires (e.g. 8025009):
          Stage 1: Renew via saved QQ uin + p_skey/skey (tries stripped & unstripped uin).
          Stage 2: If p_skey expired, silently renew via same-account local PC QQ if online.
        """
        with self.lock:
            if not self.cred or self.cred.get("account_type") != 1:
                return False
            extra = dict(self.cred.get("extra_cookies") or {})
            raw_uin = str(extra.get("uin") or extra.get("p_uin") or "")
            uin_digits = raw_uin.lstrip("oO").lstrip("0")

            # Stage 1: Saved p_skey / skey renewal
            if extra.get("p_skey") or extra.get("skey"):
                try:
                    new_id, new_tk, wg_cookies = self._wegame_exchange_qq_cookies(extra)
                    self.cred["tgp_id"] = new_id
                    self.cred["tgp_ticket"] = new_tk
                    self.cred["refreshedAt"] = int(time.time())
                    for k in PERSISTED_COOKIE_KEYS:
                        if wg_cookies.get(k):
                            extra[k] = wg_cookies[k]
                    self.cred["extra_cookies"] = extra
                    self._save_cred()
                    self._log("已自动静默续期 WeGame 登录票据，无需重新登录")
                    return True
                except Exception as e:
                    self._log(f"本地票据自动续期未通过: {e}")

            # Stage 2: Same-account PC QQ silent renewal
            if uin_digits and self._try_refresh_via_local_qq(uin_digits):
                return True

            return False

    def _persist_rotated_cookies(self, ck, old_snapshot):
        changed = False
        with self.lock:
            if not self.cred:
                return
            extra = self.cred.setdefault("extra_cookies", {})
            for k in ("tgp_ticket", "tgp_id", "p_skey", "skey", "pt4_token"):
                nv = ck.get(k)
                if nv and nv != old_snapshot.get(k):
                    extra[k] = nv
                    if k == "tgp_ticket":
                        self.cred["tgp_ticket"] = nv
                    elif k == "tgp_id":
                        self.cred["tgp_id"] = nv
                    changed = True
            if changed:
                self.cred["refreshedAt"] = int(time.time())
                self._save_cred()

    def _pallas_post(
        self,
        url,
        payload,
        referer="https://www.wegame.com.cn/helper/df/score-detail/",
        timeout=20,
        _auth_retried=False,
    ):
        ck = self._pallas_cookies()
        old_snap = {k: ck.get(k, "") for k in ("tgp_ticket", "tgp_id", "p_skey", "skey", "pt4_token")}

        st, body = 0, b""
        last_net_err = None
        for attempt in range(2):
            try:
                st, _, body = _http_raw(
                    "POST",
                    url,
                    headers={
                        "Referer": referer,
                        "Origin": "https://www.wegame.com.cn",
                        "trpc-caller": "wegame.pallas.web.DfmBattle",
                    },
                    json_body=payload,
                    cookie_map=ck,
                    timeout=timeout,
                )
                if st in (502, 503, 504) and attempt == 0:
                    time.sleep(1.0)
                    continue
                last_net_err = None
                break
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                last_net_err = e
                if attempt == 0:
                    time.sleep(1.0)
                    continue
        if last_net_err is not None:
            raise RuntimeError(f"连接 WeGame 网络波动: {last_net_err}")

        self._persist_rotated_cookies(ck, old_snap)

        raw = body.decode("utf-8", "replace")
        try:
            j = json.loads(raw)
        except Exception:
            if st in (401, 403) and not _auth_retried and self._try_refresh_wegame_ticket():
                return self._pallas_post(url, payload, referer=referer, timeout=timeout, _auth_retried=True)
            raise RuntimeError(f"WeGame 接口返回异常 (HTTP {st}): {raw[:140]}")

        res = j.get("result") or {}
        err_code = int(res.get("error_code", 0) or 0)
        err_msg = str(res.get("error_message") or "")

        if err_code == 8000022:
            raise RuntimeError("WeGame 触发了人机风控校验 (8000022)，请先在浏览器打开一次 WeGame 三角洲助手或稍后再同步")
        if err_code != 0 and _is_auth_error(st, err_code, err_msg):
            if not _auth_retried and self._try_refresh_wegame_ticket():
                return self._pallas_post(url, payload, referer=referer, timeout=timeout, _auth_retried=True)
            raise AuthExpiredError(f"WeGame 登录态已过期 ({err_code})，请点击「QQ 快捷登录」或扫码重新登录: {err_msg}")
        if err_code != 0:
            raise RuntimeError(f"WeGame 接口错误 ({err_code}): {err_msg or j}")
        return j

    def _load_role_info(self):
        acct_type = int(self.cred.get("account_type") or 1)
        try:
            j = self._pallas_post(
                WG_ROLE_INFO_URL,
                {"from_src": "df_web", "account_type": acct_type, "area": 36},
                referer="https://www.wegame.com.cn/helper/df/score/",
            )
            ri = j.get("role_info") or {}
            if ri.get("openid"):
                self.cred["openid"] = str(ri["openid"])
            if ri.get("area"):
                self.cred["area"] = int(ri["area"])
            name = (
                ri.get("charac_name")
                or ri.get("role_name")
                or ri.get("name")
                or ri.get("nick_name")
                or ri.get("player_name")
                or ""
            )
            if name:
                self.cred["characName"] = urllib.parse.unquote(str(name))
            self._log(
                f"GetRoleInfo 成功: role={self.cred.get('characName') or '未知'}, "
                f"openid={(self.cred.get('openid') or '')[:8]}…, area={self.cred.get('area')}"
            )
        except Exception as e:
            self._log(f"GetRoleInfo 提示: {e}")

    def fetch_sol_records(self, max_pages=10, cover_hours=72):
        """
        Fetch live per-match Extraction (烽火地带) records from WeGame DfmBattle/GetBattleList.
        Strictly enforces the cover_hours window cutoff so stale/last-month matches never leak in.
        """
        with self.lock:
            if not self.cred:
                raise AuthExpiredError("请先登录 QQ 或微信账号")
            if not self.cred.get("openid"):
                self._load_role_info()
                self._save_cred()
            openid = self.cred.get("openid") or ""
            area = int(self.cred.get("area") or 36)
            acct_type = int(self.cred.get("account_type") or 1)

        if not openid:
            raise RuntimeError("未获取到三角洲游戏角色 openid，请确认当前账号已创建三角洲角色且未在 WeGame 隐藏战绩")

        self._ensure_maps_loaded()
        now_ms = int(time.time() * 1000)
        cutoff_ms = now_ms - cover_hours * 3600 * 1000
        max_future_ms = now_ms + 10 * 60 * 1000

        all_items = []
        pages_fetched = 0
        errors = []
        after_cursor = None
        prev_cursor_ms = None

        for page in range(1, max_pages + 1):
            payload = {
                "from_src": "df_web",
                "size": 20,
                "openid": openid,
                "area": area,
                "queue": "sol",
                "after": after_cursor,
                "account_type": acct_type,
                "filters": [],
            }
            try:
                j = self._pallas_post(WG_BATTLE_LIST_URL, payload)
            except AuthExpiredError:
                raise
            except Exception as e:
                err_msg = str(e)
                errors.append(f"第 {page} 页: {err_msg}")
                self._log(f"GetBattleList 第 {page} 页失败: {err_msg}")
                if page == 1:
                    raise RuntimeError(err_msg)
                break

            pages_fetched += 1
            sols = j.get("sols") or []
            if not isinstance(sols, list) or not sols:
                break

            all_items.extend(sols)

            # Stop immediately once we reach older than cover_hours (even on page 1)
            page_times = [t for t in (_parse_wegame_time_ms(x) for x in sols) if t]
            next_cursor = sols[-1].get("dtEventTime")
            next_cursor_ms = _parse_wegame_time_ms(sols[-1])

            if not next_cursor or next_cursor == after_cursor:
                break
            if page_times and min(page_times) < cutoff_ms:
                break
            if prev_cursor_ms is not None and next_cursor_ms is not None and next_cursor_ms >= prev_cursor_ms:
                break

            after_cursor = next_cursor
            prev_cursor_ms = next_cursor_ms
            if page < max_pages:
                time.sleep(0.3)

        normalized = []
        seen = set()
        skipped_old = 0
        for raw in all_items:
            rec = normalize_wegame_sol_record(raw, self.map_dict)
            if not rec or rec["id"] in seen:
                continue
            if rec["t"] < cutoff_ms or rec["t"] > max_future_ms:
                skipped_old += 1
                continue
            seen.add(rec["id"])
            normalized.append(rec)

        normalized.sort(key=lambda x: x["t"])
        self._log(
            f"WeGame 逐局同步完成: 翻页 {pages_fetched} 页，近 {cover_hours}h 有效 {len(normalized)} 局"
            + (f"（已过滤超时窗旧局 {skipped_old} 局）" if skipped_old else "")
        )
        return {
            "records": normalized,
            "pagesFetched": pages_fetched,
            "rawCount": len(all_items),
            "skippedOld": skipped_old,
            "errors": errors,
            "syncedAt": int(time.time() * 1000),
        }
