"""帝国时代4 炼狱/炼狱合作 队友战绩悬浮窗（record 分支：额外把每局结算写进 战绩记录.csv）。
读游戏日志 warnings.log 里的 "GAME -- Human Player" 行拿到同局玩家 ID，再查 aoe4world 公开 API。
只读日志和公开接口，不碰游戏内存。双击运行；`python mates.pyw --test` 跑自检。
"""
import base64
import csv
import html
import json
import os
import pathlib
import re
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
import zlib

LOG = os.path.join(os.path.expanduser("~"), "Documents", "My Games", "Age of Empires IV", "warnings.log")
API = "https://aoe4world.com/api/v0/players/{}"
HUMAN = re.compile(r"GAME -- Human Player: (\d+) (.+) (\d+) -?\d+ (\S+)\s*$")
MODES = (("rogue_coop", "炼狱合作"), ("rogue", "炼狱"))
# Relic 官方统计：合作关卡 k(0-7) 难度 d(0 剧情…7 最高) 的记录用时(秒)在 stat 30000+8k+d（来自游戏 tuning_presentation 的 missions 表，
# 已用游戏内“45 分 2 秒 = 2702”核对）。k 顺序：争夺海岸 大名风云 森林之主 寸草必争 海上劫掠者 地峡入侵 失落沙漠 雷鸣与号角
RELIC = "https://aoe-api.worldsedgelink.com/community/leaderboard/GetAvatarStatForProfile?title=age4&profile_ids=%5B{}%5D"
MAPS = 8
TOP = 7
COUNTRIES = {  # 常见的写中文，其余显示两位国家代码
    "cn": "中国", "tw": "台湾", "hk": "香港", "mo": "澳门", "jp": "日本", "kr": "韩国", "sg": "新加坡",
    "my": "马来西亚", "vn": "越南", "th": "泰国", "ph": "菲律宾", "id": "印尼", "in": "印度",
    "us": "美国", "ca": "加拿大", "mx": "墨西哥", "br": "巴西", "ar": "阿根廷", "cl": "智利", "co": "哥伦比亚",
    "gb": "英国", "de": "德国", "fr": "法国", "es": "西班牙", "it": "意大利", "nl": "荷兰", "pl": "波兰",
    "ru": "俄罗斯", "ua": "乌克兰", "tr": "土耳其", "se": "瑞典", "au": "澳大利亚", "nz": "新西兰",
}
CIVS = {  # 日志里的文明键名 -> 游戏中文名（取自游戏 attrib\racebps 与简中语言包）
    "abbasid": "黑衣大食王朝", "abbasid_ha_01": "阿尤布人", "byzantine": "拜占庭人", "byzantine_ha_mac": "马其顿王朝",
    "chinese": "中国人", "chinese_ha_01": "朱子遗训", "english": "英格兰人", "french": "法兰西人",
    "french_ha_01": "圣女贞德", "hre": "神圣罗马帝国", "hre_ha_01": "龙之骑士团", "japanese": "日本人",
    "japanese_ha_sen": "战国大名", "jin_dynasty": "金朝", "lancaster": "兰开斯特王朝", "malian": "马里人",
    "mongol": "蒙古人", "mongol_ha_gol": "金帐汗国", "ottoman": "奥斯曼人", "rus": "罗斯人", "scots": "苏格兰人",
    "sultanate": "德里苏丹国", "sultanate_ha_tug": "图格鲁克王朝", "templar": "圣殿骑士团", "vikings": "维京人",
}
DIFFS = ("最易", "简单", "中等", "困难", "极难", "专家", "疯狂", "炼狱")
MEDALS = ((2700, "金"), (2100, "银"), (1500, "铜"))  # 游戏奖牌列表：45/35/25 分钟
CSV_PATH = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "战绩记录.csv")
HTML_PATH = CSV_PATH[:-4] + ".html"
ESCAPE_PATH = os.path.join(os.path.dirname(CSV_PATH), "逃跑记录.json")
# 结算消息 GameResultNotificationMessage 里每个玩家的统计项（键名是游戏自己的）
STATS = (("ekills", "击杀"), ("sqprod", "生产单位"), ("sqlost", "损失单位"), ("bprod", "建造建筑"),
         ("blost", "损失建筑"), ("upg", "科技"), ("abil", "技能次数"), ("totalcmds", "操作数"), ("inactperiod", "挂机秒数"))
AGES = ("2本", "3本", "4本")
AGE_OF = {"dark_age": "2本", "feudal_age": "3本", "castle_age": "4本"}  # “从 X 升级完成” -> 到了几本
AGE_DONE = re.compile(r"Age up complete from (dark_age|feudal_age|castle_age) for player id (\d+)")
COLS = ["日期", "时间", "matchID", "地图", "难度", "玩家", "profile_id", "文明", "是我", "结果", "用时秒", "奖牌", *AGES,
        "经验", *(label for _, label in STATS), "APM"]
STAMP = re.compile(r"\[(\d\d:\d\d:\d\d)")
CLOCK = re.compile(r"\[(\d\d):(\d\d):(\d\d)\.(\d+)\]")
OUTCOME = re.compile(r"RNT_StatsUpdate: (\w+) notification, profileID (\d+)")
STEAM_XML = "https://steamcommunity.com/profiles/{}/?xml=1"
STEAM_MINI = "https://steamcommunity.com/miniprofile/{}"
STEAM_PROFILE = "https://steamcommunity.com/profiles/{}/"
STEAM_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
STEAM_ID64_BASE = 76561197960265728
PLAYFAB_PAIR = re.compile(r"AddRLinkIDPlayFabIDPair called for RLinkID (\d+), PlayFabID ([0-9A-Fa-f]+)")
PLAYFAB_STEAM = re.compile(r"Received Platform Account ID from ([0-9A-Fa-f]+) : (\d{17})\b")
MATCH_STEAM = re.compile(r"Match Started - \[(\d+) /steam/(\d{17})\]")
PLAYFAB_ERASE = re.compile(r"ErasePairWithPlayFabID called for PlayFabID ([0-9A-Fa-f]+)")
PLAYFAB_REASON = re.compile(r"\[PlayFab\] Reason:\s*(\d+)")
TAKEOVER = re.compile(r"MOD -- Player (.+?) set to AI Type: Remote Human Takeover")
PLAYER_KILLED = re.compile(r"Player \[(.+?)\] killed on game tick \[\d+\] due to \[(.+?)\]")


def parse_match(text):
    """返回最近一局的 (地图, [(名字, profile_id, 文明)])；没开过局返回 (None, [])。"""
    start = text.rfind("GAME -- Scenario:")
    if start < 0:
        return None, []
    block = text[start:]
    scenario = block.split("\n", 1)[0].rsplit("\\", 1)[-1].strip()
    players = []
    for line in block.splitlines():
        m = HUMAN.search(line)
        if m:
            players.append((m.group(2), m.group(3), m.group(4)))
        elif players and "GAME -- " not in line:
            break  # 玩家行是连续的一段，读完就停
    return scenario, players


def escape_match_key(text):
    """启动时间 + 最近一局的开局日志行，结算前即可标记，重启软件后保持一致。"""
    session = re.search(r"started at ([^\r\n]+)", text)
    start = text.rfind("GAME -- Scenario:")
    if not session or start < 0:
        return None
    line_start = text.rfind("\n", 0, start) + 1
    return session.group(1) + "|" + text[line_start:].splitlines()[0]


def load_escape_marks(path=None):
    try:
        with open(path or ESCAPE_PATH, encoding="utf-8") as f:
            marks = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(marks, dict) or any(
            not isinstance(games, list) or any(not isinstance(key, str) for key in games)
            for games in marks.values()):
        raise ValueError("逃跑记录格式错误，应为玩家 ID 对应的对局列表")
    return marks


def set_escape_mark(pid, match_key, marked, path=None):
    path = path or ESCAPE_PATH
    marks = load_escape_marks(path)
    games = marks.setdefault(pid, [])
    if marked and match_key not in games:
        games.append(match_key)
    elif not marked and match_key in games:
        games.remove(match_key)
    if not games:
        marks.pop(pid)
    # 写完再替换，避免中途退出破坏原记录。
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(marks, f, ensure_ascii=False, indent=2)
    os.replace(path + ".tmp", path)


def clock(line):
    m = CLOCK.search(line)
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + int(m[4]) / 1000 if m else None


def track(ctx, line):
    """按行更新：玩家槽位、开局时刻、暂停累计、各槽位升本时间（游戏内秒，已扣暂停）。
    已用真实日志核对：扣暂停后的结束时刻与结算 gt 只差约 3 秒。"""
    if "GAME -- Scenario:" in line:
        ctx.update(slots={}, t0=None, paused=0, pause_at=None, ages={})
    h = HUMAN.search(line)
    if h:
        ctx.setdefault("slots", {})[h.group(3)] = h.group(1)
    if "GAME -- Starting mission" in line:
        ctx.update(t0=clock(line), paused=0, pause_at=None, ages={})
    if ctx.get("t0") is None:
        return
    t = clock(line)
    if t is None:
        return
    if t < ctx["t0"]:
        t += 86400  # 跨午夜
    if "SimulationController::Pause 1" in line and ctx["pause_at"] is None:
        ctx["pause_at"] = t
    elif "SimulationController::Pause 0" in line and ctx["pause_at"] is not None:
        ctx["paused"] += t - ctx["pause_at"]
        ctx["pause_at"] = None
    a = AGE_DONE.search(line)
    if a:
        ctx["ages"].setdefault(a.group(2), {}).setdefault(AGE_OF[a.group(1)], t - ctx["t0"] - ctx["paused"])


def live_ages(text):
    """当前（最近）一局每个玩家的升本时间 {profile_id: {"2本": 秒, ...}}。"""
    start = text.rfind("GAME -- Scenario:")
    if start < 0:
        return {}
    ctx = {}
    for line in text[start:].splitlines():
        track(ctx, line)
    return {pid: ctx.get("ages", {}).get(slot, {}) for pid, slot in ctx.get("slots", {}).items()}


def parse_steam_ids(text):
    """从日志提取 {profile_id: steam_id64}；PlayFab 与 Match Started 均在 Scenario 之前出现。"""
    pf_to_pid = {}
    steam_ids = {}
    for line in text.splitlines():
        m = PLAYFAB_PAIR.search(line)
        if m:
            pf_to_pid[m.group(2).upper()] = m.group(1)
            continue
        m = PLAYFAB_STEAM.search(line)
        if m:
            pid = pf_to_pid.get(m.group(1).upper())
            if pid:
                steam_ids[pid] = m.group(2)
            continue
        m = MATCH_STEAM.search(line)
        if m:
            steam_ids[m.group(1)] = m.group(2)
    return steam_ids


def _elapsed(t1, t2):
    if t1 is None or t2 is None:
        return None
    d = t2 - t1
    return d + 86400 if d < -43200 else d


def live_exits(text, players=None):
    """分析最近一局中玩家的中途退出/断线原因，返回 {profile_id: {kind, label, pf_reason, delay}}。"""
    start = text.rfind("GAME -- Scenario:")
    if start < 0:
        return {}
    if players is None:
        _, players = parse_match(text)
    if not players:
        return {}
    pids = {pid for _, pid, _ in players}
    name_to_pids = {}
    for name, pid, _ in players:
        name_to_pids.setdefault(name, []).append(pid)
    # PlayFab 映射建立在进图前，需扫最近一局之前的内容拿到最新配对
    pf_to_pid = {m.group(2).upper(): m.group(1) for m in PLAYFAB_PAIR.finditer(text[:start])}
    events = {}  # pid -> {pf_reason, pf_time, sync_time, takeover_time, killed_reason}
    pending_ep = None  # 收集 EndpointDestroyed 后续几行的 remote/reason/playfab_id

    def flush_ep():
        nonlocal pending_ep
        if not pending_ep:
            return
        pid = pf_to_pid.get(pending_ep.get("pf_id", ""))
        if pending_ep.get("remote") and pid in pids:
            ev = events.setdefault(pid, {})
            ev.setdefault("pf_reason", pending_ep.get("reason"))
            ev.setdefault("pf_time", pending_ep.get("time"))
        pending_ep = None

    for line in text[start:].splitlines():
        if "roguemodedebriefingpage.xaml" in line or '"GameResultNotificationMessage"' in line:
            break  # 已进入结算页，后续离房不算中途退出
        t = clock(line)
        if "PartyStateChangeType::EndpointDestroyed" in line:
            flush_ep()
            pending_ep = {"time": t, "remote": False, "reason": None, "pf_id": "", "lines": 0}
            continue
        if pending_ep is not None:
            pending_ep["lines"] += 1
            if "[PlayFab] Endpoint is remote" in line:
                pending_ep["remote"] = True
            else:
                rm = PLAYFAB_REASON.search(line)
                if rm:
                    pending_ep["reason"] = int(rm.group(1))
                else:
                    em = PLAYFAB_ERASE.search(line)
                    if em:
                        pending_ep["pf_id"] = em.group(1).upper()
                        flush_ep()
                        continue
            if pending_ep["lines"] >= 6:
                flush_ep()
        if "[ServerSynchronization] Peer disconnected" in line:
            for ev in events.values():
                if ev.get("pf_time") is not None and ev.get("sync_time") is None:
                    ev["sync_time"] = t
        tm = TAKEOVER.search(line)
        if tm:
            matched = name_to_pids.get(tm.group(1), [])
            if len(matched) == 1:
                events.setdefault(matched[0], {}).setdefault("takeover_time", t)
        km = PLAYER_KILLED.search(line)
        if km and km.group(2) != "unused player":
            matched = name_to_pids.get(km.group(1), [])
            if len(matched) == 1:
                events.setdefault(matched[0], {}).setdefault("killed_reason", km.group(2))
    flush_ep()

    result = {}
    for pid, ev in events.items():
        reason = ev.get("pf_reason")
        pf_t = ev.get("pf_time")
        sync_t = ev.get("sync_time") if ev.get("sync_time") is not None else ev.get("takeover_time")
        delay = _elapsed(pf_t, sync_t)
        killed = (ev.get("killed_reason") or "").lower()
        if reason == 0:
            result[pid] = {"kind": "quit", "label": "主动退出（菜单/Alt+F4）", "pf_reason": 0, "delay": delay}
        elif reason == 1:
            if sync_t is not None:
                if delay is not None and delay >= 20:
                    label = f"疑似掉线/崩溃（失联后{round(delay)}秒超时）"
                else:
                    label = "非正常断开（Reason:1）"
                result[pid] = {"kind": "drop", "label": label, "pf_reason": 1, "delay": delay}
            else:
                result[pid] = {"kind": "pending", "label": "PlayFab已失联（等待同步超时…）", "pf_reason": 1, "delay": None}
        elif reason == 2:
            result[pid] = {"kind": "kicked", "label": "被移出网络（Reason:2）", "pf_reason": 2, "delay": delay}
        elif ev.get("takeover_time") is not None:
            result[pid] = {"kind": "takeover", "label": "已退出（AI接管）", "pf_reason": None, "delay": None}
        elif "surrender" in killed or "resign" in killed:
            result[pid] = {"kind": "quit", "label": "主动投降", "pf_reason": None, "delay": None}
    return result


def _steam_result(online, game="", privacy=""):
    online = (online or "").strip().lower()
    game = html.unescape((game or "").strip())
    privacy = (privacy or "").strip().lower()
    if online == "in-game":
        if "age of empires iv" in game.lower():
            return {"state": "aoe4", "game": game, "privacy": privacy, "label": "Steam: 游戏中(AoE4)"}
        short = (game[:16] + "…") if len(game) > 17 else (game or "其他游戏")
        return {"state": "other_game", "game": game, "privacy": privacy, "label": f"Steam: 玩{short}"}
    if online == "online":
        return {"state": "online", "game": "", "privacy": privacy, "label": "Steam: 在线(未在游戏)"}
    if privacy and privacy != "public":
        return {"state": "private", "game": "", "privacy": privacy, "label": "Steam: 离线/私密"}
    return {"state": "offline", "game": "", "privacy": privacy, "label": "Steam: 离线(或隐身)"}


def parse_steam_xml(xml_text):
    """解析 Steam 公开资料 XML，返回 {state, game, privacy, label}。"""
    root = ET.fromstring(xml_text)
    if root.tag == "response" and root.findtext("error"):
        return {"state": "error", "game": "", "privacy": "", "label": "Steam: 查无此人"}
    privacy = root.findtext("privacyState") or ""
    online = root.findtext("onlineState") or ""
    ig = root.find("inGameInfo")
    game = ig.findtext("gameName") if ig is not None else ""
    return _steam_result(online, game, privacy)


def parse_steam_miniprofile(html_text):
    """解析 Steam miniprofile HTML 片段（轻量且不易触发 429）。"""
    m_state = re.search(r'class="persona\s+(in-game|online|offline)\b', html_text)
    if not m_state:
        raise ValueError("miniprofile 未找到在线状态")
    m_game = re.search(r'class="miniprofile_game_name">([^<]+)<', html_text)
    return _steam_result(m_state.group(1), m_game.group(1) if m_game else "")


def parse_steam_profile_html(html_text):
    """兜底解析 Steam 主页 HTML。"""
    if "profile_private_info" in html_text and "profile_in_game_header" not in html_text:
        return _steam_result("offline", "", "private")
    m_hdr = re.search(r'class="profile_in_game_header"[^>]*>([^<]+)<', html_text)
    hdr = (m_hdr.group(1) if m_hdr else "").strip().lower()
    m_game = re.search(r'class="profile_in_game_name"[^>]*>([^<]+)<', html_text)
    game = m_game.group(1) if m_game else ""
    if "in-game" in hdr:
        return _steam_result("in-game", game, "public")
    if "online" in hdr:
        return _steam_result("online", "", "public")
    return _steam_result("offline", "", "public")


def fetch_steam(steam_id):
    headers = {"User-Agent": STEAM_UA, "Accept-Language": "en-US,en;q=0.9"}
    acc_id = int(steam_id) - STEAM_ID64_BASE
    try:
        req = urllib.request.Request(STEAM_MINI.format(acc_id), headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            return parse_steam_miniprofile(r.read().decode("utf-8", "replace"))
    except Exception:
        req = urllib.request.Request(STEAM_PROFILE.format(steam_id), headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            return parse_steam_profile_html(r.read().decode("utf-8", "replace"))


def exit_steam_hint(exit_info, steam_info, init_steam=None):
    """结合退局日志与 Steam 状态给出简短辅助判断。"""
    if not exit_info or not isinstance(steam_info, dict):
        return ""
    st = steam_info.get("state")
    init_st = init_steam.get("state") if isinstance(init_steam, dict) else None
    if st == "other_game":
        return " · Steam已切其他游戏"
    if st == "online":
        return " · Steam仍在线(未断网)"
    if st == "aoe4" and exit_info.get("kind") in ("drop", "takeover"):
        return " · Steam仍在AoE4中"
    if st == "offline" and init_st in ("aoe4", "online"):
        return " · Steam同步离线(像真断网)"
    return ""


def mmss(seconds):
    return f"{int(seconds) // 60}:{int(seconds) % 60:02d}" if seconds not in (None, "") else ""


def medal(seconds):
    return next((n for sec, n in MEDALS if seconds >= sec), "无")


def parse_results(text):
    """扫整份日志，每局结算每个玩家一行（dict，键见 COLS）。"""
    m = re.search(r"started at (\d{4}-\d{2}-\d{2})", text)
    date = m.group(1) if m else ""  # shortcut: 用游戏启动日期，跨午夜的局会记成前一天
    ctx = {"map": "", "dif": "", "names": {}, "civs": {}}
    rows, last = [], {}
    for line in text.splitlines():
        track(ctx, line)
        if "GAME -- Scenario:" in line:
            ctx.update(map=line.rsplit("\\", 1)[-1].strip(), names={}, civs={})
        h = HUMAN.search(line)
        if h:
            ctx["names"][h.group(3)], ctx["civs"][h.group(3)] = h.group(2), h.group(4)
        if '"MatchStartMessage"' in line:
            b = re.search(r'"(eNq[A-Za-z0-9+/=]+)"', line)
            try:
                raw = zlib.decompress(base64.b64decode(b.group(1))).rstrip(b"\0")
                d = json.loads(raw.decode("utf-8", "replace"))["dif"]  # 里面有非 UTF-8 字节
                ctx["dif"] = DIFFS[d] if 0 <= d < len(DIFFS) else d
            except Exception:  # 行被截断或格式变了：难度留空
                ctx["dif"] = ""
        if '"GameResultNotificationMessage"' in line:
            try:
                msg = json.loads(line.split("message=", 1)[1])
            except (IndexError, ValueError):  # 超过 4095 字符被游戏截断的行
                continue
            me, body = str(msg[2]), msg[3]
            t = STAMP.search(line)
            last = {}
            for p in body[0]:
                pid, stats = str(p[0]), dict(p[6])
                row = {"日期": date, "时间": t.group(1) if t else "", "matchID": body[3], "地图": ctx["map"],
                       "难度": ctx["dif"], "玩家": ctx["names"].get(pid, ""), "profile_id": pid,
                       "文明": CIVS.get(ctx["civs"].get(pid, ""), ctx["civs"].get(pid, "")), "是我": int(pid == me), "结果": "",
                       "用时秒": stats.get("gt", 0), "奖牌": medal(stats.get("gt", 0)), "经验": p[8]}
                row.update({label: stats.get(key, "") for key, label in STATS})
                ages = ctx.get("ages", {}).get(ctx.get("slots", {}).get(pid), {})
                row.update({a: mmss(ages.get(a)) for a in AGES})
                row["APM"] = apm(row)
                rows.append(row)
                last[pid] = row
        o = OUTCOME.search(line)
        if o and o.group(2) in last:
            # shortcut: 只见过 Win，Loss 是猜的；其他词原样记下，等看到失败局再确认
            last[o.group(2)]["结果"] = {"Win": "胜", "Loss": "负"}.get(o.group(1), o.group(1))
    return rows


def apm(row):
    """整局平均每分钟操作数 = 操作数 / (用时秒 / 60)。"""
    try:
        return round(int(row["操作数"]) * 60 / int(row["用时秒"]))
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return ""


def load_csv(path=None):
    try:
        with open(path or CSV_PATH, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.DictReader(f))
    except OSError:
        return []
    for r in rows:  # 旧版文件没有 APM 列，读的时候补算
        if not r.get("APM"):
            r["APM"] = apm(r)
    return rows


def save_new(rows, path=None):
    """只追加 CSV 里还没有的 (matchID, profile_id)，且已有胜负结果的行；返回新增行数。"""
    path = path or CSV_PATH
    old = load_csv(path)
    seen = {(r["matchID"], r["profile_id"]) for r in old}
    new = [r for r in rows if (str(r["matchID"]), str(r["profile_id"])) not in seen and r["结果"]]
    if old:
        with open(path, encoding="utf-8-sig", newline="") as f:
            header = next(csv.reader(f), [])
    if old and header != COLS:  # 旧版表头（比如少了 APM、升本列）：整份按新表头重写
        fresh = {(str(r["matchID"]), str(r["profile_id"])): r for r in rows}
        for r in old:  # 日志里还在的局，顺手补上新列
            f = fresh.get((r["matchID"], r["profile_id"]), {})
            r.update({k: f[k] for k in COLS if not r.get(k) and f.get(k) not in (None, "")})
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLS, extrasaction="ignore")
            w.writeheader()
            w.writerows(old + new)
        return len(new)
    if new:
        # 新文件写 BOM，Excel 打开中文不乱码
        with open(path, "a", encoding="utf-8" if old else "utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=COLS)
            if not old:
                w.writeheader()
            w.writerows(new)
    return len(new)


# 网页里每个玩家一行只放各自的数据；同局/金牌胜率/逃跑是按全部本地记录现算的，不存进 CSV
PLAYER_COLS = ["玩家", "文明", "同局", "金牌胜率", *AGES, *(label for _, label in STATS), "APM", "逃跑"]


def map_stats(records):
    """按地图统计我自己的局数和金牌胜场，返回 [(地图中文名, 局数, 金牌胜数)]（按局数降序）。"""
    stats = {}
    for r in records:
        if str(r.get("是我")) == "1" and r.get("地图"):
            name = map_name(r["地图"])
            n, gold = stats.get(name, (0, 0))
            stats[name] = (n + 1, gold + int(r.get("结果") == "胜" and r.get("奖牌") == "金"))
    return sorted(((k, v[0], v[1]) for k, v in stats.items()), key=lambda x: (-x[1], x[0]))


def write_html(records, path=None, escape_path=None):
    """把记录写成浏览器能直接打开的网页：每局一块（局信息一行 + 每个玩家一行），最新的局在最上面。"""
    games = {}
    for r in records:
        games.setdefault(r.get("matchID"), []).append(r)
    esc = lambda v: html.escape(str(v if v is not None else ""))
    try:
        marks = load_escape_marks(escape_path)
    except (OSError, ValueError):
        marks = {}
    head = "".join(f"<th>{esc(c)}</th>" for c in PLAYER_COLS)
    blocks = []
    mates = {}
    for r in records:
        pid = str(r.get("profile_id") or "")
        if pid not in mates:
            is_me = str(r.get("是我")) == "1"
            n, gold = with_me(records, pid) if not is_me else (0, 0)
            esc_n = len(marks.get(pid, [])) if not is_me else 0
            mates[pid] = {"同局": n or "—", "金牌胜率": f"{gold * 100 // n}%" if n else "—",
                          "逃跑": f"{esc_n}次" if esc_n else "—"}
    for rows in reversed(list(games.values())):
        rows = [dict(r, **mates[str(r.get("profile_id") or "")]) for r in rows]
        rows.sort(key=lambda r: str(r.get("是我")) != "1")  # 自己排第一
        g = rows[0]
        try:
            t = int(g.get("用时秒") or 0)
            dur = f"{t // 60}分{t % 60:02d}秒"
        except ValueError:
            dur = ""
        result = g.get("结果", "")
        info = " · ".join(x for x in (f"{esc(g.get('日期'))} {esc(str(g.get('时间', ''))[:5])}", esc(g.get("难度")),
                                      f'<b class="{"win" if result == "胜" else "lose"}">{esc(result)}</b>',
                                      f"{esc(g.get('奖牌'))}牌" if g.get("奖牌") not in ("", "无", None) else "",
                                      dur) if x)
        players = "".join(
            "<tr{}>{}</tr>".format(' class="me"' if str(r.get("是我")) == "1" else "",
                                   "".join(f"<td>{esc(r.get(c, ''))}</td>" for c in PLAYER_COLS))
            for r in rows)
        blocks.append(f'<tbody><tr class="game"><td colspan="{len(PLAYER_COLS)}">{info}</td></tr>{players}</tbody>')
    ms = map_stats(records)
    map_bar = ""
    if ms:
        chips = "".join(f'<span class="chip">{esc(m)} <b>{g * 100 // n}%</b> ({g}/{n})</span>' for m, n, g in ms)
        map_bar = f'<div class="maps">各图金牌率：{chips}</div>'
    page = f"""<!doctype html><html lang="zh"><meta charset="utf-8"><title>炼狱战绩记录</title>
<style>body{{font-family:"Microsoft YaHei",sans-serif;margin:16px;color:#222}}
table{{border-collapse:collapse;font-size:14px}}th,td{{padding:4px 10px;white-space:nowrap;text-align:right}}
td:nth-child(-n+2),th:nth-child(-n+2){{text-align:left}}
th{{background:#eee;position:sticky;top:0;border-bottom:1px solid #ccc}}
tr.game td{{text-align:left;background:#f3f5f8;font-weight:600;padding-top:14px;border-top:2px solid #9aa4b2}}
tr.me{{background:#fff7d6}}b.win{{color:#1a7f37}}b.lose{{color:#c0392b}}
.maps{{margin:6px 0 12px;font-size:13px;display:flex;flex-wrap:wrap;gap:6px;align-items:center}}
.chip{{background:#f0f3f7;border:1px solid #d8dee6;border-radius:12px;padding:2px 9px}}</style>
<h2>炼狱战绩记录</h2><p>{esc(summary(records))}（黄色行是你自己）</p>{map_bar}
<table><thead><tr>{head}</tr></thead>{"".join(blocks)}</table></html>"""
    with open(path or HTML_PATH, "w", encoding="utf-8") as f:
        f.write(page)


CIV_HTML_PATH = CSV_PATH[:-4] + "_文明升本.html"


def secs(text):
    """"m:ss" -> 秒；空或格式不对返回 None。"""
    try:
        m, s = str(text).split(":")
        return int(m) * 60 + int(s)
    except ValueError:
        return None


def civ_ages(records, civ):
    """我用这个文明（中文名）的每局记录（新的在前）和各本平均秒数 {"2本": 秒或 None}。"""
    mine = [r for r in records if str(r.get("是我")) == "1" and r.get("文明") == civ]
    avg = {}
    for a in AGES:
        vals = [v for v in (secs(r.get(a)) for r in mine) if v is not None]
        avg[a] = sum(vals) / len(vals) if vals else None
    return mine[::-1], avg


def write_civ_html(records, first=None, path=None):
    """每个文明一块：最上面一行是平均，下面是每局的升本时间；first（当前文明）排最前。"""
    civs = {}
    for r in records:
        if str(r.get("是我")) == "1" and r.get("文明"):
            civs[r["文明"]] = civs.get(r["文明"], 0) + 1
    order = sorted(civs, key=lambda c: (c != first, -civs[c]))
    esc = lambda v: html.escape(str(v if v is not None else ""))
    cols = ["日期", "时间", "难度", "结果", "奖牌", *AGES]
    blocks = []
    for civ in order:
        games, avg = civ_ages(records, civ)
        avg_row = '<tr class="avg"><td colspan="5">平均</td>' + "".join(f"<td>{mmss(avg[a]) or '—'}</td>" for a in AGES) + "</tr>"
        rows = "".join("<tr>" + "".join(f"<td>{esc(str(g.get(c, ''))[:5] if c == '时间' else g.get(c, ''))}</td>" for c in cols) + "</tr>"
                       for g in games)
        tag = ' <span class="now">当前文明</span>' if civ == first else ""
        blocks.append(f'<h3>{esc(civ)}{tag} <small>{len(games)} 局</small></h3><table><thead><tr>'
                      + "".join(f"<th>{c}</th>" for c in cols) + f"</tr></thead><tbody>{avg_row}{rows}</tbody></table>")
    page = f"""<!doctype html><html lang="zh"><meta charset="utf-8"><title>文明升本时间</title>
<style>body{{font-family:"Microsoft YaHei",sans-serif;margin:16px;color:#222}}h3{{margin:22px 0 6px}}small{{color:#888;font-weight:normal}}
.now{{font-size:12px;background:#f2c94c;color:#222;border-radius:4px;padding:1px 6px;vertical-align:middle}}
table{{border-collapse:collapse;font-size:14px}}th,td{{padding:4px 12px;white-space:nowrap;text-align:right;border-bottom:1px solid #eee}}
th:nth-child(-n+5),td:nth-child(-n+5){{text-align:left}}th{{background:#eee}}tr.avg td{{background:#fff7d6;font-weight:700}}</style>
<h2>我的文明升本时间</h2><p>只统计你自己的局；时间是游戏内时间（已扣暂停）。</p>
{"".join(blocks) or "<p>还没有记录。</p>"}</html>"""
    with open(path or CIV_HTML_PATH, "w", encoding="utf-8") as f:
        f.write(page)


def summary(records):
    """我自己的本地战绩：总局数、各奖牌、其他（负或未知）。"""
    mine = [r for r in records if str(r["是我"]) == "1"]
    if not mine:
        return "本地记录：还没有（打完一局后自动记录）"
    c = {n: sum(r["结果"] == "胜" and r["奖牌"] == n for r in mine) for _, n in MEDALS}
    other = len(mine) - sum(c.values())
    return f"本地记录：{len(mine)} 局  金{c['金']} 银{c['银']} 铜{c['铜']} 其他{other}"


def with_me(records, pid):
    """本地记录里这个玩家和我同局几次、其中几次金牌胜（只有“胜且金牌”算赢）。"""
    mine = {r.get("matchID"): r for r in records if str(r.get("是我")) == "1"}
    games = {r.get("matchID") for r in records
             if r.get("profile_id") == str(pid) and r.get("matchID") in mine and str(r.get("是我")) != "1"}
    gold = sum(mine[m]["结果"] == "胜" and mine[m]["奖牌"] == "金" for m in games)
    return len(games), gold


def _num(val):
    try:
        return float(val) if val not in (None, "") else None
    except (TypeError, ValueError):
        return None


def current_match_rows(text):
    """若当前（最近）一局已出结算，返回 {profile_id: row}；对局进行中返回 {}。"""
    start = text.rfind("GAME -- Scenario:")
    if start < 0 or '"GameResultNotificationMessage"' not in text[start:]:
        return {}
    rows = parse_results(text[start:])
    return {str(r["profile_id"]): r for r in rows}


def _avg_apm(rows):
    vals = [v for v in (_num(r.get("APM")) for r in rows) if v is not None]
    return round(sum(vals) / len(vals)) if vals else None


def _kd_ratio(rows):
    """战损比 K/D = 总击杀 / 总损失单位。"""
    kills, lost = 0.0, 0.0
    for r in rows:
        k, l = _num(r.get("击杀")), _num(r.get("损失单位"))
        if k is not None and l is not None:
            kills += k
            lost += l
    return round(kills / lost, 2) if lost > 0 else None


def my_profile(records):
    """统计本地记录里我自己的历史均APM、战损比（总击杀/总损失单位）与击杀比（我的总击杀/同局队友总击杀）。"""
    mine = {r.get("matchID"): r for r in records if str(r.get("是我")) == "1"}
    my_kills, mate_kills = 0.0, 0.0
    for r in records:
        mid = r.get("matchID")
        if mid in mine and str(r.get("是我")) != "1":
            yk, mk = _num(mine[mid].get("击杀")), _num(r.get("击杀"))
            if yk is not None and mk is not None:
                my_kills += yk
                mate_kills += mk
    rows = list(mine.values())
    return {
        "apm": _avg_apm(rows),
        "kd": _kd_ratio(rows),
        "kill_ratio": round(my_kills / mate_kills, 2) if mate_kills > 0 else None,
    }


def mate_profile(records, pid):
    """统计本地记录里老队友的同局历史均APM、战损比与击杀比。"""
    mine = {r.get("matchID"): r for r in records if str(r.get("是我")) == "1"}
    mate_rows, mate_kills, my_kills = [], 0.0, 0.0
    for r in records:
        mid = r.get("matchID")
        if str(r.get("profile_id")) == str(pid) and mid in mine and str(r.get("是我")) != "1":
            mate_rows.append(r)
            mk, yk = _num(r.get("击杀")), _num(mine[mid].get("击杀"))
            if mk is not None and yk is not None:
                mate_kills += mk
                my_kills += yk
    return {
        "apm": _avg_apm(mate_rows),
        "kd": _kd_ratio(mate_rows),
        "kill_ratio": round(mate_kills / my_kills, 2) if my_kills > 0 else None,
    }


def my_profile_with(records, pid):
    """统计与指定队友同局的那些局里，我自己的历史均APM、战损比与击杀比。"""
    mine = {r.get("matchID"): r for r in records if str(r.get("是我")) == "1"}
    mids, my_kills, mate_kills = set(), 0.0, 0.0
    for r in records:
        mid = r.get("matchID")
        if str(r.get("profile_id")) == str(pid) and mid in mine and str(r.get("是我")) != "1":
            mids.add(mid)
            yk, mk = _num(mine[mid].get("击杀")), _num(r.get("击杀"))
            if yk is not None and mk is not None:
                my_kills += yk
                mate_kills += mk
    rows = [mine[m] for m in mids]
    return {
        "apm": _avg_apm(rows),
        "kd": _kd_ratio(rows),
        "kill_ratio": round(my_kills / mate_kills, 2) if mate_kills > 0 else None,
    }


def fmt_mate_profile(prof):
    parts = []
    if prof.get("apm") is not None:
        parts.append(f"均APM {prof['apm']}")
    if prof.get("kd") is not None:
        parts.append(f"战损比 {prof['kd']:.2f}")
    if prof.get("kill_ratio") is not None:
        parts.append(f"击杀比 {prof['kill_ratio']:.2f}x")
    return " · ".join(parts)


def fmt_match_row(row, other_row=None):
    """格式化单局具体数据：APM、击杀、挂机秒数、战损比（击杀/损失单位）与击杀比（对对方击杀倍数）。"""
    parts = []
    if row.get("APM") not in (None, ""):
        parts.append(f"APM {row['APM']}")
    if row.get("击杀") not in (None, ""):
        parts.append(f"击杀 {row['击杀']}")
    if row.get("挂机秒数") not in (None, ""):
        parts.append(f"挂机 {row['挂机秒数']}s")
    kd = _kd_ratio([row])
    if kd is not None:
        parts.append(f"战损比 {kd:.2f}")
    if other_row is not None:
        k1, k2 = _num(row.get("击杀")), _num(other_row.get("击杀"))
        if k1 is not None and k2 and k2 > 0:
            parts.append(f"击杀比 {k1 / k2:.2f}x")
    return " · ".join(parts)


def play_exit_alert(kind):
    """队友主动退出/失联时异步轻响提示音（仅 Windows，无声卡环境静默忽略）。"""
    def _beep():
        try:
            import winsound
            if kind in ("quit", "kicked"):
                try:
                    winsound.Beep(880, 110)
                    winsound.Beep(660, 140)
                except RuntimeError:
                    winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            else:
                try:
                    winsound.Beep(520, 160)
                except RuntimeError:
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
        except Exception:
            pass
    threading.Thread(target=_beep, args=(), daemon=True).start()


MAP_NAMES = (("coast", "争夺海岸"), ("daimyo", "大名风云"), ("forest", "森林之主"), ("steppe", "寸草必争"),
             ("sea_raid", "海上劫掠者"), ("scot", "地峡入侵"), ("desert", "失落沙漠"), ("tughlaq", "雷鸣与号角"),
             ("jungle", "雷鸣与号角"))


def map_name(scenario):
    s = (scenario or "").lower()
    return next((zh for key, zh in MAP_NAMES if key in s), scenario or "")


def fetch(pid):
    req = urllib.request.Request(API.format(pid), headers={"User-Agent": "aoe4-inferno-mates"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def fetch_relic(pid):
    req = urllib.request.Request(RELIC.format(pid), headers={"User-Agent": "aoe4-inferno-mates"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return {s["avatarstat_id"]: s["value"] for s in json.load(r).get("avatarStatsForProfile", [])}


def coop_info(stats):
    """合作各图在炼狱难度的奖牌数 {金,银,铜} 和打过的最高难度序号（没有记录为 None）。"""
    best = max((d for k in range(MAPS) for d in range(TOP + 1) if 30000 + 8 * k + d in stats), default=None)
    count = {name: 0 for _, name in MEDALS}
    for k in range(MAPS):
        name = next((n for sec, n in MEDALS if stats.get(30000 + 8 * k + TOP, 0) >= sec), None)
        if name:
            count[name] += 1
    return count, best


def fmt_coop(stats):
    count, best = coop_info(stats)
    if best is None:
        return "合作关卡：没有任何记录（新手）"
    medals = " ".join(f"{n}{c}" for n, c in count.items())
    return f"炼狱合作奖牌（共{MAPS}图）：{medals}   打过的最高难度：{DIFFS[best]}"


def streak(n):
    """aoe4world 用负数表示连败。"""
    return f"连胜{n}" if n >= 0 else f"连败{-n}"


def region(player):
    """country 来自对方 Steam 资料，可能没填或乱填。"""
    code = (player.get("country") or "").lower()
    return COUNTRIES.get(code, code.upper() or "未填")


def fmt(player):
    """player = aoe4world 玩家资料；country 来自对方 Steam 资料，可能没填或乱填。"""
    modes = player.get("modes") or {}
    parts = [f"地区：{region(player)}"]
    for key, label in MODES:
        v = modes.get(key)
        if v:
            parts.append(f"{label} {v['games_count']}局 胜率{v['win_rate']:.0f}% 连胜{v['streak']}")
        else:
            parts.append(f"{label} 无记录")
    return "   ".join(parts)


def my_id(text, players):
    """从服务器消息的接收者中识别本机玩家，并用本局名单核对。"""
    ids = {pid for _, pid, _ in players}
    recipients = set(re.findall(r'message=\[0,"\w+",([1-9]\d*),', text)) & ids
    if len(recipients) == 1:
        return next(iter(recipients))
    return None


# 窗口配色
BG, CARD, ME_CARD, FG, MUTED, LINE = "#1b1e24", "#262a33", "#2f2a1c", "#e8e8e8", "#9aa1ad", "#3a404c"
MEDAL_COLORS = {"金": "#f2c94c", "银": "#c9d1db", "铜": "#d08a4e"}
GOOD, WARN, BAD, ACCENT = "#5cc87a", "#f0a04b", "#ef6b62", "#6cb4ff"
FONT = "Microsoft YaHei UI"


def run_gui():
    import tkinter as tk
    from tkinter import messagebox

    root = tk.Tk()
    root.title("炼狱队友")
    root.attributes("-topmost", True)
    root.configure(bg=BG)
    root.minsize(460, 120)

    def lab(parent, text, size=10, color=FG, bold=False, bg=None, **pack):
        w = tk.Label(parent, text=text, fg=color, bg=bg or parent["bg"],
                     font=(FONT, size, "bold" if bold else "normal"), anchor="w", justify="left")
        w.pack(**(pack or {"side": "left"}))
        return w

    header = tk.Frame(root, bg=BG, padx=12, pady=8)
    header.pack(fill="x")
    lab(header, "炼狱队友", 13, bold=True)
    map_lbl = lab(header, "", 11, ACCENT, side="right")
    mine_lbl = lab(root, "", 9, MUTED, padx=12, pady=(0, 6), fill="x")
    body = tk.Frame(root, bg=BG, padx=10)
    body.pack(fill="both", expand=True)
    foot = tk.Frame(root, bg=BG, pady=8)
    foot.pack(fill="x")
    state = {"key": None, "info": {}, "me": None, "ages": {}, "match_key": None, "match_rows": {},
             "exits": {}, "steam_ids": {}, "steam": {}, "steam_init": {}, "steam_rechecked": set(),
             "alerted": set(), "sound": True}

    def my_civ():
        players = state.get("last", (None, []))[1]
        return next((CIVS.get(c, c) for _, pid, c in players if pid == state["me"]), None)

    def open_civ_page():
        write_civ_html(load_csv(), first=my_civ())
        webbrowser.open(pathlib.Path(CIV_HTML_PATH).as_uri())

    def open_record_page():
        write_html(load_csv())
        webbrowser.open(pathlib.Path(HTML_PATH).as_uri())

    def toggle_sound():
        state["sound"] = not state["sound"]
        sound_btn.config(text=f"退局提示音：{'开' if state['sound'] else '关'}",
                         fg=FG if state["sound"] else MUTED)

    btns = tk.Frame(foot, bg=BG)
    btns.pack()
    for text, cmd in (("打开战绩表", open_record_page), ("文明升本", open_civ_page)):
        tk.Button(btns, text=text, command=cmd, bg=CARD, fg=FG, activebackground=LINE, activeforeground=FG,
                  relief="flat", bd=0, font=(FONT, 9), padx=12, pady=3, cursor="hand2").pack(side="left", padx=4)
    sound_btn = tk.Button(btns, text="退局提示音：开", command=toggle_sound, bg=CARD, fg=FG,
                          activebackground=LINE, activeforeground=FG, relief="flat", bd=0,
                          font=(FONT, 9), padx=10, pady=3, cursor="hand2")
    sound_btn.pack(side="left", padx=4)

    def mark_escape(pid, match_key, marked):
        try:
            set_escape_mark(pid, match_key, marked)
        except (OSError, ValueError) as e:
            messagebox.showerror("保存逃跑标记失败", str(e), parent=root)
            return
        render(*state["last"])

    def get_steam_id(pid):
        sid = state["steam_ids"].get(pid)
        if not sid:
            p = state["info"].get(pid, {}).get("player")
            if isinstance(p, dict) and p.get("steam_id"):
                sid = str(p["steam_id"])
        return sid

    def query_steam(pid, key, is_init=False):
        sid = get_steam_id(pid)
        if not sid or state["key"] != key:
            return
        state["steam"][pid] = "查询中…"
        if state.get("last"):
            render(*state["last"])

        def worker():
            try:
                res = fetch_steam(sid)
            except urllib.error.HTTPError as e:
                res = {"state": "error", "game": "", "privacy": "", "label": f"Steam: 失败({e.code})"}
            except Exception:
                res = {"state": "error", "game": "", "privacy": "", "label": "Steam: 查询失败"}
            def done():
                if state["key"] == key:
                    state["steam"][pid] = res
                    if is_init and pid not in state["steam_init"]:
                        state["steam_init"][pid] = res
                    if state.get("last"):
                        render(*state["last"])
            root.after(0, done)

        threading.Thread(target=worker, args=(), daemon=True).start()

    def card(name, pid, civ, records, marks, marks_error):
        is_me = pid == state["me"]
        bg = ME_CARD if is_me else CARD
        c = tk.Frame(body, bg=bg, padx=12, pady=8, highlightthickness=1, highlightbackground=LINE)
        c.pack(fill="x", pady=4)
        if state["me"] and not is_me:
            row = tk.Frame(c, bg=bg)
            row.pack(side="bottom", fill="x", pady=(4, 0))
            games = marks.get(pid, [])
            match_key = state["match_key"]
            marked = match_key in games
            lab(row, "逃跑记录读取失败" if marks_error else f"手动记录：逃跑 {len(games)} 次",
                10, BAD if marks_error or games else MUTED)
            tk.Button(row, text="撤销本局逃跑" if marked else "标记本局逃跑",
                      command=lambda: mark_escape(pid, match_key, not marked),
                      state="normal" if match_key and not marks_error else "disabled",
                      bg=LINE, fg=WARN if marked else FG, activebackground=CARD, activeforeground=FG,
                      relief="flat", bd=0, font=(FONT, 9), padx=8, pady=2,
                      cursor="hand2").pack(side="right")
            exit_info = state["exits"].get(pid)
            if exit_info:
                erow = tk.Frame(c, bg=bg)
                erow.pack(side="bottom", fill="x", pady=(4, 0))
                ecolor = BAD if exit_info["kind"] in ("quit", "kicked") else WARN
                hint = exit_steam_hint(exit_info, state["steam"].get(pid), state["steam_init"].get(pid))
                lab(erow, f"本局退出：{exit_info['label']}{hint}", 10, ecolor, bold=True)
        top = tk.Frame(c, bg=bg)
        top.pack(fill="x")
        lab(top, name, 12, MEDAL_COLORS["金"] if is_me else FG, bold=True)
        lab(top, f"  {CIVS.get(civ, civ)}", 10, MUTED)
        info = state["info"].get(pid, {})
        p, coop = info.get("player"), info.get("coop")
        if is_me:
            lab(top, f"你 · {region(p)}" if isinstance(p, dict) else "你", 9, MEDAL_COLORS["金"], side="right")
        else:
            sid_top = get_steam_id(pid)
            if sid_top:
                tk.Button(top, text="Steam",
                          command=lambda s=sid_top: webbrowser.open(f"https://steamcommunity.com/profiles/{s}"),
                          bg=LINE, fg=ACCENT, activebackground=CARD, activeforeground=FG,
                          relief="flat", bd=0, font=(FONT, 8), padx=6, pady=1, cursor="hand2").pack(side="right", padx=(4, 0))
            tk.Button(top, text="AoE4W",
                      command=lambda p_id=pid: webbrowser.open(f"https://aoe4world.com/players/{p_id}"),
                      bg=LINE, fg=ACCENT, activebackground=CARD, activeforeground=FG,
                      relief="flat", bd=0, font=(FONT, 8), padx=6, pady=1, cursor="hand2").pack(side="right", padx=(6, 0))
            if isinstance(p, dict):
                lab(top, region(p), 9, MUTED, side="right")
        if not info:
            lab(c, "查询中…", 9, MUTED, fill="x")
            return
        # 第 1 行：场次胜率
        row = tk.Frame(c, bg=bg)
        row.pack(fill="x", pady=(4, 0))
        if isinstance(p, dict):
            modes = p.get("modes") or {}
            for key, label in MODES:
                v = modes.get(key)
                text = f"{label} {v['games_count']}局 · 胜率{v['win_rate']:.0f}% · {streak(v['streak'])}" if v else f"{label} 无记录"
                lab(row, text + "    ", 10, FG if v else MUTED)
        else:
            lab(row, f"aoe4world 查询失败：{p}", 9, BAD)
        # 第 2 行：炼狱合作奖牌
        row = tk.Frame(c, bg=bg)
        row.pack(fill="x", pady=(2, 0))
        if isinstance(coop, dict):
            count, best = coop_info(coop)
            if best is None:
                lab(row, "没有任何合作记录 · 疑似新手", 10, BAD, bold=True)
            else:
                lab(row, "炼狱奖牌 ", 10, MUTED)
                for n, k in count.items():
                    lab(row, f"{n} {k}  ", 10, MEDAL_COLORS[n] if k else MUTED, bold=bool(k))
                lab(row, f"/ {MAPS}图", 9, MUTED)
                if best < TOP or count["金"] == 0:
                    lab(row, f"   最高只到{DIFFS[best]}" if best < TOP else "   炼狱没拿过金牌", 10, WARN, bold=True)
        else:
            lab(row, f"官方统计查询失败：{coop}", 9, BAD)
        # 升本时间（日志实时）
        ages = state["ages"].get(pid, {})
        row = tk.Frame(c, bg=bg)
        row.pack(fill="x", pady=(2, 0))
        for a in AGES:
            lab(row, f"{a} ", 10, MUTED)
            lab(row, mmss(ages[a]) if a in ages else "—", 10, FG if a in ages else MUTED, bold=a in ages)
            lab(row, "    ", 10)
        # 右边：我自己用这个文明（自己的或队友的）的历史平均，拿来对比
        games, avg = civ_ages(records, CIVS.get(civ, civ))
        who = "本文明" if is_me else "我玩此文明"
        if games:
            text = " / ".join(mmss(avg[a]) or "—" for a in AGES)
            lab(row, f"{who}平均 {text}（{len(games)}局）", 9, ACCENT, side="right")
        else:
            lab(row, f"{who}还没有记录", 9, MUTED, side="right")
        # 自己卡片：已结算显示本局具体数据（APM/击杀/挂机/战损比/击杀比），未结算显示历史均APM、战损比与击杀比
        if is_me:
            cur_me = state["match_rows"].get(pid)
            other_rows = [r for k, r in state["match_rows"].items() if k != pid]
            my_hist = fmt_mate_profile(my_profile(records))
            if cur_me:
                other_ref = {"击杀": sum(_num(r.get("击杀")) or 0 for r in other_rows)} if other_rows else None
                cur_text = fmt_match_row(cur_me, other_ref)
                if cur_text:
                    mrow = tk.Frame(c, bg=bg)
                    mrow.pack(fill="x", pady=(2, 0))
                    lab(mrow, f"本局：{cur_text}" + (f"   （历史：{my_hist}）" if my_hist else ""), 9, MEDAL_COLORS["金"])
            elif my_hist:
                mrow = tk.Frame(c, bg=bg)
                mrow.pack(fill="x", pady=(2, 0))
                lab(mrow, f"历史：{my_hist}", 9, MUTED)
        # 第 3 行：和我的同局记录（只有本地记录） + Steam 在线状态
        if state["me"] and not is_me:
            n, gold = with_me(records, pid)
            row = tk.Frame(c, bg=bg)
            row.pack(fill="x", pady=(2, 0))
            if n:
                rate = gold * 100 // n
                lab(row, f"与你同局 {n} 次 · 金牌胜率 ", 10, ACCENT)
                lab(row, f"{rate}%", 10, GOOD if rate >= 70 else WARN if rate >= 40 else BAD, bold=True)
                lab(row, f"（{gold}/{n}）", 9, MUTED)
            else:
                lab(row, "第一次和你同局", 10, MUTED)
            sid = get_steam_id(pid)
            st = state["steam"].get(pid)
            if sid:
                cur_key = state["key"]
                tk.Button(row, text="查Steam", command=lambda p=pid, k=cur_key: query_steam(p, k),
                          bg=LINE, fg=FG, activebackground=CARD, activeforeground=FG,
                          relief="flat", bd=0, font=(FONT, 8), padx=6, pady=1, cursor="hand2").pack(side="right")
                if isinstance(st, dict):
                    scolor = GOOD if st["state"] == "aoe4" else WARN if st["state"] in ("online", "other_game") else MUTED
                    lab(row, st["label"] + "  ", 9, scolor, side="right")
                elif isinstance(st, str):
                    lab(row, f"Steam: {st}  ", 9, MUTED, side="right")
            else:
                lab(row, "Steam: 非Steam/未知", 9, MUTED, side="right")
            cur_mate = state["match_rows"].get(pid)
            cur_me = state["match_rows"].get(state["me"])
            if cur_mate:
                m_text = fmt_match_row(cur_mate, cur_me)
                if m_text:
                    prow = tk.Frame(c, bg=bg)
                    prow.pack(fill="x", pady=(1, 0))
                    lab(prow, f"本局队友：{m_text}", 9, FG)
                if cur_me:
                    y_text = fmt_match_row(cur_me, cur_mate)
                    if y_text:
                        mrow = tk.Frame(c, bg=bg)
                        mrow.pack(fill="x", pady=(1, 0))
                        lab(mrow, f"本局我的：{y_text}", 9, MEDAL_COLORS["金"])
            elif n:
                prof_text = fmt_mate_profile(mate_profile(records, pid))
                if prof_text:
                    prow = tk.Frame(c, bg=bg)
                    prow.pack(fill="x", pady=(1, 0))
                    lab(prow, f"同局队友：{prof_text}", 9, MUTED)
                my_with_text = fmt_mate_profile(my_profile_with(records, pid))
                if my_with_text:
                    mrow = tk.Frame(c, bg=bg)
                    mrow.pack(fill="x", pady=(1, 0))
                    lab(mrow, f"同局我的：{my_with_text}", 9, MEDAL_COLORS["金"])

    def render(scenario, players):
        records = load_csv()
        caption = summary(records).replace("本地记录：", "我的本地战绩  ")
        if not state["me"]:
            caption += "    等待识别本人…"
        mine_lbl.config(text=caption, fg=MUTED)
        marks, marks_error = {}, None
        try:
            marks = load_escape_marks()
        except (OSError, ValueError) as e:
            marks_error = str(e)
            mine_lbl.config(text=f"无法读取逃跑记录：{e}", fg=BAD)
        map_lbl.config(text=map_name(scenario))
        for w in body.winfo_children():
            w.destroy()
        for name, pid, civ in sorted(players, key=lambda p: p[1] != state["me"]):
            card(name, pid, civ, records, marks, marks_error)

    def lookup(pid, scenario, players, key):
        info = {}
        for k, get in (("player", fetch), ("coop", fetch_relic)):
            try:
                info[k] = get(pid)
            except Exception as e:  # 网络或接口问题只影响这一项
                info[k] = str(e)
        def done():
            if state["key"] == key:
                state["info"][pid] = info
                render(scenario, players)
                if pid != state["me"] and pid not in state["steam"] and get_steam_id(pid):
                    query_steam(pid, key, is_init=True)
        root.after(0, done)

    def poll():
        match_changed = False
        need_render = False
        try:
            with open(LOG, encoding="utf-8", errors="replace") as f:
                text = f.read()
            scenario, players = parse_match(text)
            if players:
                me = my_id(text, players)
                if me is None:
                    own_ids = {r["profile_id"] for r in load_csv() if r["是我"] == "1"}
                    if len(own_ids) == 1:
                        me = next((pid for _, pid, _ in players if pid in own_ids), None)
                match_key = escape_match_key(text)
                match_changed = me != state["me"]
                state["match_key"], state["me"] = match_key, me
                state["steam_ids"] = parse_steam_ids(text)
            ages = live_ages(text)
            if ages != state["ages"]:
                state["ages"] = ages
                need_render = True
            exits = live_exits(text, players) if players else {}
            if exits != state["exits"]:
                state["exits"] = exits
                need_render = True
            match_rows = current_match_rows(text) if players else {}
            if match_rows != state["match_rows"]:
                state["match_rows"] = match_rows
                need_render = True
            try:
                if save_new(parse_results(text)) or not os.path.exists(HTML_PATH):
                    write_html(load_csv())
                    need_render = True
            except OSError as e:
                mine_lbl.config(text=f"写不进记录文件：{e}", fg=BAD)
        except OSError:
            scenario, players = None, []
            mine_lbl.config(text=f"找不到日志：{LOG}", fg=BAD)
        if not state["key"] and not players:
            mine_lbl.config(text=summary(load_csv()) + "    等待开局…")
        key = (state["match_key"], scenario, tuple(players))
        if players and key != state["key"]:
            state["key"], state["info"], state["last"] = key, {}, (scenario, players)
            state["steam"], state["steam_init"], state["steam_rechecked"] = {}, {}, set()
            # 刚切换到本局（或刚打开软件读到历史局）时，把已存在的退出状态标记为已提醒，避免启动瞬间乱响
            state["alerted"] = {(key, pid, ex["kind"]) for pid, ex in state["exits"].items()}
            render(scenario, players)
            for _, pid, _ in players:
                threading.Thread(target=lookup, args=(pid, scenario, players, key), daemon=True).start()
        elif players and (match_changed or need_render):
            render(scenario, players)
        # 队友新出现断线/退出时，立即查一次 Steam 状态，并在 30 秒后再补查一次；同时触发声音提醒
        if players and state["key"] == key:
            for pid, ex in state["exits"].items():
                if pid != state["me"] and ex["kind"] in ("quit", "drop", "kicked", "takeover", "pending"):
                    tag = (key, pid, ex["kind"])
                    if tag not in state["steam_rechecked"] and get_steam_id(pid):
                        state["steam_rechecked"].add(tag)
                        query_steam(pid, key)
                        root.after(30000, lambda p=pid, k=key: query_steam(p, k))
                    if tag not in state["alerted"]:
                        state["alerted"].add(tag)
                        if state["sound"]:
                            play_exit_alert(ex["kind"])
        root.after(3000, poll)

    poll()
    root.mainloop()


def self_test():
    sample = "\n".join([
        "(I) [14:44:17.564] [000017060]: GAME -- Scenario: data:scenarios\\rogue\\rogue_forest_coop\\rogue_forest_coop",
        "(I) [14:44:17.564] [000017060]: GAME -- Win Condition Name: rogue_mode",
        "(I) [14:44:17.564] [000017060]: GAME -- Human Player: 0 PlayerA 1001 0 french_ha_01",
        "(I) [14:44:17.564] [000017060]: GAME -- AI Player: 1 2 AI 炼狱 -1 1 hre",
        "(I) [14:44:17.564] [000017060]: GAME -- Human Player: 6 队友 B 2002 0 ottoman",
        "(I) [14:44:18.209] [000017060]: Automatch2Internal - Server told us to host",
        "(I) [14:44:19.000] [000017060]: GAME -- Human Player: 9 不该算 1 0 x",
    ])
    assert parse_match("no match here") == (None, [])
    scenario, players = parse_match("GAME -- Scenario: old\nGAME -- Human Player: 0 旧 1 0 x\n" + sample)
    assert scenario == "rogue_forest_coop", scenario
    assert players == [("PlayerA", "1001", "french_ha_01"), ("队友 B", "2002", "ottoman")], players
    assert "炼狱合作 73局 胜率74% 连胜2" in fmt({"country": "cn", "modes": {"rogue_coop": {"games_count": 73, "win_rate": 74.0, "streak": 2}}})
    assert "炼狱 无记录" in fmt({}) and "地区：未填" in fmt({})
    assert "地区：中国" in fmt({"country": "cn"}) and "地区：IS" in fmt({"country": "is"})
    assert "新手" in fmt_coop({1: 5})
    s = fmt_coop({30007: 2702, 30015: 2100, 30055: 693, 30013: 21})
    assert "金1 银1 铜0" in s and "最高难度：炼狱" in s, s
    assert "最高难度：疯狂" in fmt_coop({30006: 1600})
    import tempfile
    res = ('(I) [15:30:29.166] [1]: WebSocketConnection::ProcessMessages: message=[0,"GameResultNotificationMessage",1001,'
           '[[[1001,868,5,0,[0,-1],9,[["gt",2714],["ekills",3362]],0,350,[]],[2002,868,6,0,[0,-1],9,[["gt",1600],["ekills",10]],0,350,[]]],'
           '[],[],777,""]]')
    blob = base64.b64encode(zlib.compress(b'{"dif":7,"x":"\xff\xff"}\0', 9)).decode()  # 游戏用 9 级，开头是 eNq
    start = f'(I) [14:44:17.521] [1]: message=[0,"MatchStartMessage",1001,[[],"{blob}"]]'
    log = "\n".join(["RelicCardinal started at 2026-11-29 14:41", sample, start, res,
                     "(I) [15:30:29.181] [1]: RNT_StatsUpdate: Win notification, profileID 1001, race =5",
                     "(I) [15:30:29.181] [1]: RNT_StatsUpdate: Loss notification, profileID 2002, race =6"])
    # 手动逃跑标记：同局去重、跨局累计、按 ID 区分、撤销与重新读取。
    scratch = pathlib.Path(__file__).resolve().parent / "scratch"
    scratch.mkdir(exist_ok=True)
    escape_path = os.path.join(tempfile.mkdtemp(dir=scratch), "逃跑记录.json")
    key = escape_match_key(log)
    assert key and escape_match_key(log + "\nmore log lines") == key
    assert escape_match_key("no match") is None
    next_key = escape_match_key(log.replace("14:44:17.564", "16:44:17.564"))
    assert next_key != key
    assert load_escape_marks(escape_path) == {}
    set_escape_mark("2002", key, True, escape_path)
    set_escape_mark("2002", key, True, escape_path)
    assert load_escape_marks(escape_path) == {"2002": [key]}
    set_escape_mark("2002", next_key, True, escape_path)
    set_escape_mark("3003", key, True, escape_path)
    set_escape_mark("2002", key, False, escape_path)
    assert load_escape_marks(escape_path) == {"2002": [next_key], "3003": [key]}
    with open(escape_path, "w", encoding="utf-8") as f:
        f.write('{"2002": 2}')
    try:
        set_escape_mark("2002", key, True, escape_path)
    except ValueError:
        pass
    else:
        raise AssertionError("损坏的逃跑记录不能被覆盖")
    assert pathlib.Path(escape_path).read_text(encoding="utf-8") == '{"2002": 2}'
    timed = log.replace(start, start + "\n" + "\n".join([
        "(I) [14:44:30.000] [1]: GAME -- Starting mission: x",
        "(I) [14:45:00.000] [1]: GAME -- SimulationController::Pause 1",
        "(I) [14:45:10.000] [1]: GAME -- SimulationController::Pause 0",
        "(I) [14:45:40.500] [1]: Age up complete from dark_age for player id 0",
        "(I) [14:45:41.000] [1]: Age up complete from dark_age for player id 1",
        "(I) [14:50:30.000] [1]: Age up complete from feudal_age for player id 6",
    ]))
    la = live_ages(timed)  # AI 槽位(1)的升本不算到任何人头上
    assert (la["1001"], la["2002"]) == ({"2本": 60.5}, {"3本": 350.0}), la
    tr = parse_results(timed)
    assert [(r["2本"], r["3本"], r["4本"]) for r in tr] == [("1:00", "", ""), ("", "5:50", "")], tr
    assert live_ages("nothing") == {} and mmss(None) == "" and mmss(61) == "1:01"
    rows = parse_results(log)
    assert [(r["玩家"], r["奖牌"], r["结果"], r["击杀"], r["是我"]) for r in rows] == \
        [("PlayerA", "金", "胜", 3362, 1), ("队友 B", "铜", "负", 10, 0)], rows
    assert rows[0]["难度"] == "炼狱", rows[0]
    assert (rows[0]["文明"], rows[1]["文明"]) == ("圣女贞德", "奥斯曼人"), rows
    assert rows[0]["地图"] == "rogue_forest_coop" and rows[0]["日期"] == "2026-11-29" and rows[0]["时间"] == "15:30:29"
    path = os.path.join(tempfile.mkdtemp(), "t.csv")
    assert save_new(rows, path) == 2 and save_new(rows, path) == 0  # 重复扫描不重复记
    rec = load_csv(path)
    assert rec[0]["APM"] == "", rec[0]  # 测试数据没有操作数
    assert apm({"操作数": "2959", "用时秒": "2714"}) == 65 and apm({"操作数": "", "用时秒": "0"}) == ""
    old_csv = os.path.join(os.path.dirname(path), "old.csv")
    with open(old_csv, "w", encoding="utf-8-sig", newline="") as f:
        f.write("matchID,profile_id,是我,结果,用时秒,操作数\n1,1001,1,胜,2700,2700\n")
    assert save_new([], old_csv) == 0 and load_csv(old_csv)[0]["APM"] == "60"
    with open(old_csv, encoding="utf-8-sig") as f:
        assert f.readline().strip().endswith(",APM")  # 旧表头被升级
    assert summary(rec) == "本地记录：1 局  金1 银0 铜0 其他0", summary(rec)
    assert with_me(rec, 2002) == (1, 1) and with_me(rec, 1001) == (0, 0)
    # 只有“我这局胜且金牌”算赢：再加一局银牌胜、一局负
    more = [dict(r, matchID=m, 奖牌=md, 结果=res) for m, md, res in (("888", "银", "胜"), ("999", "无", "负")) for r in rec]
    assert with_me(rec + more, 2002) == (3, 1)
    assert map_name("rogue_forest_coop") == "森林之主" and map_name("rogue_tughlaq_jungle_coop") == "雷鸣与号角"
    assert map_name("xyz") == "xyz" and map_name(None) == ""
    assert streak(2) == "连胜2" and streak(-1) == "连败1" and streak(0) == "连胜0"
    assert my_id('message=[0,"PresenceMessage",0,[]]\nmessage=[0,"PresenceMessage",1001,[]]', players) == "1001"
    assert my_id('message=[0,"PresenceMessage",9999,[]]', players) is None
    assert coop_info({30007: 2702, 30015: 2100}) == ({"金": 1, "银": 1, "铜": 0}, 7) and coop_info({})[1] is None
    hp = path[:-4] + ".html"
    write_html(rec + [{"玩家": "<b>", "是我": "0", "结果": "负"}], hp)
    page = open(hp, encoding="utf-8").read()
    # 表头 1 行 + 2 局各 1 行局信息 + 3 个玩家行；不再有 地图/是我/经验 列
    assert "&lt;b&gt;" in page and page.count("<tr") == 6 and page.count('class="game"') == 2 and 'class="me"' in page
    assert not any(f"<th>{c}</th>" in page for c in ("地图", "是我", "经验", "profile_id", "matchID")), page
    assert "<th>同局</th><th>金牌胜率</th><th>2本</th>" in page and "<td>1</td><td>100%</td>" in page, page
    assert "45分14秒" in page and "金牌" in page
    assert medal(2100) == "银" and medal(1499) == "无"
    # 文明平均升本：只算我自己的、同文明的；空值不参与平均
    civ_rec = [{"是我": "1", "文明": "金朝", "日期": "d1", "2本": "1:00", "3本": "3:00", "4本": ""},
               {"是我": "1", "文明": "金朝", "日期": "d2", "2本": "2:00", "3本": "", "4本": ""},
               {"是我": "0", "文明": "金朝", "2本": "9:00"}, {"是我": "1", "文明": "英格兰人", "2本": "0:30"}]
    games, avg = civ_ages(civ_rec, "金朝")
    assert [g["日期"] for g in games] == ["d2", "d1"] and avg == {"2本": 90, "3本": 180, "4本": None}, (games, avg)
    assert secs("6:31") == 391 and secs("") is None and secs(None) is None
    cp = path[:-4] + "_civ.html"
    write_civ_html(civ_rec, first="英格兰人", path=cp)
    cpage = open(cp, encoding="utf-8").read()
    assert cpage.index("英格兰人") < cpage.index("金朝") and "当前文明" in cpage and "1:30" in cpage, cpage
    # 退局原因识别与 Steam 状态解析
    pre_match = "\n".join([
        "(I) [15:15:23.462] [1]: PlayFabSessionHolder::AddRLinkIDPlayFabIDPair called for RLinkID 2002, PlayFabID 44417004307A55DB",
        "(I) [15:15:23.462] [1]: [PlayFab] Received Platform Account ID from 44417004307A55DB : 76561198319544399 (1)",
        "(I) [15:15:56.142] [1]: Match Started - [1001 /steam/76561198105353484], slot = 0, ranking = -1",
        sample,
    ])
    assert parse_steam_ids(pre_match) == {"2002": "76561198319544399", "1001": "76561198105353484"}
    assert live_exits(pre_match) == {}
    # 情况1：PlayFab Reason:1 刚失联（尚未超时）
    drop_pending = pre_match + "\n" + "\n".join([
        "(I) [15:33:15.879] [1]: [PlayFab] PartyStateChangeType::EndpointDestroyed",
        "(I) [15:33:15.879] [1]: [PlayFab] Endpoint is remote",
        "(I) [15:33:15.879] [1]: [PlayFab] Reason: 1",
        "(I) [15:33:15.879] [1]: PlayFabSessionHolder::ErasePairWithPlayFabID called for PlayFabID 44417004307A55DB",
    ])
    ex_p = live_exits(drop_pending)
    assert ex_p["2002"]["kind"] == "pending" and "等待同步超时" in ex_p["2002"]["label"], ex_p
    # 情况2：51 秒后帧同步超时 + AI 接管
    drop_full = drop_pending + "\n" + "\n".join([
        "(I) [15:34:06.719] [1]: [ServerSynchronization] Peer disconnected : StationID(usi:1), SyncFrame(8570)",
        "(I) [15:34:11.840] [1]: MOD -- Player 队友 B set to AI Type: Remote Human Takeover (frame 8330) (CmdAI)",
    ])
    ex_d = live_exits(drop_full)
    assert ex_d["2002"]["kind"] == "drop" and "51秒超时" in ex_d["2002"]["label"], ex_d
    # 情况3：PlayFab Reason:0 主动退出
    quit_log = drop_pending.replace("[PlayFab] Reason: 1", "[PlayFab] Reason: 0")
    ex_q = live_exits(quit_log)
    assert ex_q["2002"]["kind"] == "quit" and "主动退出" in ex_q["2002"]["label"], ex_q
    # 情况4：结算页之后的断链不算中途退出
    after_end = pre_match + "\n(I) [15:34:30.661] [1]: UI Async loading data:ui\\lobby\\pages\\roguemodedebriefingpage.xaml\n" + "\n".join([
        "(I) [15:34:31.000] [1]: [PlayFab] PartyStateChangeType::EndpointDestroyed",
        "(I) [15:34:31.000] [1]: [PlayFab] Endpoint is remote",
        "(I) [15:34:31.000] [1]: [PlayFab] Reason: 0",
        "(I) [15:34:31.000] [1]: PlayFabSessionHolder::ErasePairWithPlayFabID called for PlayFabID 44417004307A55DB",
    ])
    assert live_exits(after_end) == {}, live_exits(after_end)
    # Steam XML 解析与交叉提示
    st_aoe4 = parse_steam_xml("<profile><privacyState>public</privacyState><onlineState>in-game</onlineState><inGameInfo><gameName>Age of Empires IV: Anniversary Edition</gameName></inGameInfo></profile>")
    st_other = parse_steam_xml("<profile><privacyState>public</privacyState><onlineState>in-game</onlineState><inGameInfo><gameName>Dota 2</gameName></inGameInfo></profile>")
    st_on = parse_steam_xml("<profile><privacyState>public</privacyState><onlineState>online</onlineState></profile>")
    st_priv = parse_steam_xml("<profile><privacyState>friendsonly</privacyState><onlineState>offline</onlineState></profile>")
    st_off = parse_steam_xml("<profile><privacyState>public</privacyState><onlineState>offline</onlineState></profile>")
    assert st_aoe4["state"] == "aoe4" and st_other["state"] == "other_game" and st_on["state"] == "online"
    assert st_priv["state"] == "private" and st_off["state"] == "offline"
    assert parse_steam_miniprofile('<span class="persona in-game">A</span><span class="miniprofile_game_name">Age of Empires IV: Anniversary Edition</span>')["state"] == "aoe4"
    assert parse_steam_miniprofile('<span class="persona online">B</span>')["state"] == "online"
    assert parse_steam_miniprofile('<span class="persona offline">C</span>')["state"] == "offline"
    assert parse_steam_profile_html('<div class="profile_in_game_header">Currently Online</div>')["state"] == "online"
    assert parse_steam_profile_html('<div class="profile_private_info">This profile is private.</div>')["state"] == "private"
    assert "未断网" in exit_steam_hint(ex_d["2002"], st_on, st_aoe4)
    assert "其他游戏" in exit_steam_hint(ex_d["2002"], st_other, st_aoe4)
    assert "真断网" in exit_steam_hint(ex_d["2002"], st_off, st_aoe4)
    assert exit_steam_hint(ex_d["2002"], st_priv, st_priv) == ""
    # 老队友画像（只留均APM和战损比）、本局具体数据、各图金牌率与战绩表逃跑列
    prof_rec = [
        {"matchID": "m1", "地图": "rogue_forest_coop", "profile_id": "1001", "是我": "1", "结果": "胜", "奖牌": "金", "击杀": "1000", "损失单位": "500", "APM": "100", "挂机秒数": "10"},
        {"matchID": "m1", "地图": "rogue_forest_coop", "profile_id": "2002", "是我": "0", "结果": "胜", "奖牌": "金", "击杀": "1200", "损失单位": "800", "APM": "120", "挂机秒数": "20"},
        {"matchID": "m2", "地图": "rogue_forest_coop", "profile_id": "1001", "是我": "1", "结果": "负", "奖牌": "银", "击杀": "500", "损失单位": "250", "APM": "90", "挂机秒数": "15"},
        {"matchID": "m2", "地图": "rogue_forest_coop", "profile_id": "2002", "是我": "0", "结果": "负", "奖牌": "银", "击杀": "300", "损失单位": "200", "APM": "80", "挂机秒数": "40"},
    ]
    mp = mate_profile(prof_rec, "2002")
    assert mp == {"apm": 100, "kd": 1.5, "kill_ratio": 1.0}, mp
    assert fmt_mate_profile(mp) == "均APM 100 · 战损比 1.50 · 击杀比 1.00x"
    myp = my_profile(prof_rec)
    assert myp == {"apm": 95, "kd": 2.0, "kill_ratio": 1.0}, myp
    assert my_profile_with(prof_rec, "2002") == myp
    assert fmt_match_row({"APM": 90, "击杀": 2065, "损失单位": 1234, "挂机秒数": 30}, {"击杀": 2509}) == "APM 90 · 击杀 2065 · 挂机 30s · 战损比 1.67 · 击杀比 0.82x"
    assert set(current_match_rows(log)) == {"1001", "2002"} and current_match_rows(pre_match) == {}
    assert map_stats(prof_rec) == [("森林之主", 2, 1)], map_stats(prof_rec)
    ep_html = os.path.join(os.path.dirname(path), "esc.json")
    set_escape_mark("2002", "k1", True, ep_html)
    hp2 = os.path.join(os.path.dirname(path), "t2.html")
    write_html(prof_rec, hp2, escape_path=ep_html)
    page2 = open(hp2, encoding="utf-8").read()
    assert "<th>挂机秒数</th><th>APM</th><th>逃跑</th>" in page2 and "<td>1次</td>" in page2, page2
    assert "低活跃秒数" not in page2
    assert "各图金牌率：" in page2 and "森林之主 <b>50%</b> (1/2)" in page2, page2
    print("self-test ok")


if __name__ == "__main__":
    self_test() if "--test" in sys.argv else run_gui()
