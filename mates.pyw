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
import urllib.request
import webbrowser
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


# 网页里每个玩家一行只放各自的数据；同局/金牌胜率是按全部本地记录现算的，不存进 CSV
PLAYER_COLS = ["玩家", "文明", "同局", "金牌胜率", *AGES, *(label for _, label in STATS), "APM"]


def write_html(records, path=None):
    """把记录写成浏览器能直接打开的网页：每局一块（局信息一行 + 每个玩家一行），最新的局在最上面。"""
    games = {}
    for r in records:
        games.setdefault(r.get("matchID"), []).append(r)
    esc = lambda v: html.escape(str(v if v is not None else ""))
    head = "".join(f"<th>{esc(c)}</th>" for c in PLAYER_COLS)
    blocks = []
    mates = {}
    for r in records:
        pid = r.get("profile_id")
        if pid not in mates:
            n, gold = with_me(records, pid) if str(r.get("是我")) != "1" else (0, 0)
            mates[pid] = {"同局": n or "—", "金牌胜率": f"{gold * 100 // n}%" if n else "—"}
    for rows in reversed(list(games.values())):
        rows = [dict(r, **mates[r.get("profile_id")]) for r in rows]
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
    page = f"""<!doctype html><html lang="zh"><meta charset="utf-8"><title>炼狱战绩记录</title>
<style>body{{font-family:"Microsoft YaHei",sans-serif;margin:16px;color:#222}}
table{{border-collapse:collapse;font-size:14px}}th,td{{padding:4px 10px;white-space:nowrap;text-align:right}}
td:nth-child(-n+2),th:nth-child(-n+2){{text-align:left}}
th{{background:#eee;position:sticky;top:0;border-bottom:1px solid #ccc}}
tr.game td{{text-align:left;background:#f3f5f8;font-weight:600;padding-top:14px;border-top:2px solid #9aa4b2}}
tr.me{{background:#fff7d6}}b.win{{color:#1a7f37}}b.lose{{color:#c0392b}}</style>
<h2>炼狱战绩记录</h2><p>{esc(summary(records))}（黄色行是你自己）</p>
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


def my_id(text):
    """日志里服务器发给本机的消息第三项就是自己的 profile_id。"""
    m = re.search(r'message=\[0,"\w+",(\d+),', text)
    return m.group(1) if m else None


# 窗口配色
BG, CARD, ME_CARD, FG, MUTED, LINE = "#1b1e24", "#262a33", "#2f2a1c", "#e8e8e8", "#9aa1ad", "#3a404c"
MEDAL_COLORS = {"金": "#f2c94c", "银": "#c9d1db", "铜": "#d08a4e"}
GOOD, WARN, BAD, ACCENT = "#5cc87a", "#f0a04b", "#ef6b62", "#6cb4ff"
FONT = "Microsoft YaHei UI"


def run_gui():
    import tkinter as tk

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
    state = {"key": None, "info": {}, "me": None, "ages": {}}

    def my_civ():
        players = state.get("last", (None, []))[1]
        return next((CIVS.get(c, c) for _, pid, c in players if pid == state["me"]), None)

    def open_civ_page():
        write_civ_html(load_csv(), first=my_civ())
        webbrowser.open(pathlib.Path(CIV_HTML_PATH).as_uri())

    btns = tk.Frame(foot, bg=BG)
    btns.pack()
    for text, cmd in (("打开战绩表", lambda: webbrowser.open(pathlib.Path(HTML_PATH).as_uri())), ("文明升本", open_civ_page)):
        tk.Button(btns, text=text, command=cmd, bg=CARD, fg=FG, activebackground=LINE, activeforeground=FG,
                  relief="flat", bd=0, font=(FONT, 9), padx=12, pady=3, cursor="hand2").pack(side="left", padx=4)

    def card(name, pid, civ, records):
        is_me = pid == state["me"]
        bg = ME_CARD if is_me else CARD
        c = tk.Frame(body, bg=bg, padx=12, pady=8, highlightthickness=1, highlightbackground=LINE)
        c.pack(fill="x", pady=4)
        top = tk.Frame(c, bg=bg)
        top.pack(fill="x")
        lab(top, name, 12, MEDAL_COLORS["金"] if is_me else FG, bold=True)
        lab(top, f"  {CIVS.get(civ, civ)}", 10, MUTED)
        info = state["info"].get(pid, {})
        p, coop = info.get("player"), info.get("coop")
        if isinstance(p, dict):
            lab(top, f"你 · {region(p)}" if is_me else region(p), 9, MUTED, side="right")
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
        # 第 3 行：和我的同局记录（只有本地记录）
        if not is_me:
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

    def render(scenario, players):
        records = load_csv()
        mine_lbl.config(text=summary(records).replace("本地记录：", "我的本地战绩  "))
        map_lbl.config(text=map_name(scenario))
        for w in body.winfo_children():
            w.destroy()
        for name, pid, civ in sorted(players, key=lambda p: p[1] != state["me"]):
            card(name, pid, civ, records)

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
        root.after(0, done)

    def poll():
        try:
            with open(LOG, encoding="utf-8", errors="replace") as f:
                text = f.read()
            state["me"] = state["me"] or my_id(text)
            scenario, players = parse_match(text)
            ages = live_ages(text)
            if ages != state["ages"]:
                state["ages"] = ages
                if state["key"]:
                    render(*state["last"])  # 有人升本了
            try:
                if save_new(parse_results(text)) or not os.path.exists(HTML_PATH):
                    write_html(load_csv())
                    if state["key"]:
                        render(*state["last"])  # 刚记了新的一局，刷新统计
            except OSError as e:
                mine_lbl.config(text=f"写不进记录文件：{e}", fg=BAD)
        except OSError:
            scenario, players = None, []
            mine_lbl.config(text=f"找不到日志：{LOG}", fg=BAD)
        if not state["key"] and not players:
            mine_lbl.config(text=summary(load_csv()) + "    等待开局…")
        key = (scenario, tuple(p[1] for p in players))
        if players and key != state["key"]:
            state["key"], state["info"], state["last"] = key, {}, (scenario, players)
            render(scenario, players)
            for _, pid, _ in players:
                threading.Thread(target=lookup, args=(pid, scenario, players, key), daemon=True).start()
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
    assert my_id('(I) [1]: message=[0,"PresenceMessage",523568,[[1]]]') == "523568" and my_id("") is None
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
    print("self-test ok")


if __name__ == "__main__":
    self_test() if "--test" in sys.argv else run_gui()
