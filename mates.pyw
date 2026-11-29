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
COLS = ["日期", "时间", "matchID", "地图", "难度", "玩家", "profile_id", "文明", "是我", "结果", "用时秒", "奖牌", "经验",
        *(label for _, label in STATS), "APM"]
STAMP = re.compile(r"\[(\d\d:\d\d:\d\d)")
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


def medal(seconds):
    return next((n for sec, n in MEDALS if seconds >= sec), "无")


def parse_results(text):
    """扫整份日志，每局结算每个玩家一行（dict，键见 COLS）。"""
    m = re.search(r"started at (\d{4}-\d{2}-\d{2})", text)
    date = m.group(1) if m else ""  # shortcut: 用游戏启动日期，跨午夜的局会记成前一天
    ctx = {"map": "", "dif": "", "names": {}, "civs": {}}
    rows, last = [], {}
    for line in text.splitlines():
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
    if old and header != COLS:  # 旧版表头（比如少了 APM 列）：整份按新表头重写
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


PLAYER_COLS = ["玩家", "文明", *(label for _, label in STATS), "APM"]  # 网页里每个玩家一行只放各自的数据


def write_html(records, path=None):
    """把记录写成浏览器能直接打开的网页：每局一块（局信息一行 + 每个玩家一行），最新的局在最上面。"""
    games = {}
    for r in records:
        games.setdefault(r.get("matchID"), []).append(r)
    esc = lambda v: html.escape(str(v if v is not None else ""))
    head = "".join(f"<th>{esc(c)}</th>" for c in PLAYER_COLS)
    blocks = []
    for rows in reversed(list(games.values())):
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


def summary(records):
    """我自己的本地战绩：总局数、各奖牌、其他（负或未知）。"""
    mine = [r for r in records if str(r["是我"]) == "1"]
    if not mine:
        return "本地记录：还没有（打完一局后自动记录）"
    c = {n: sum(r["结果"] == "胜" and r["奖牌"] == n for r in mine) for _, n in MEDALS}
    other = len(mine) - sum(c.values())
    return f"本地记录：{len(mine)} 局  金{c['金']} 银{c['银']} 铜{c['铜']} 其他{other}"


def together(records, pid):
    """这个玩家和我同局过几次（只算本地记录里的）。"""
    me = {r["matchID"] for r in records if str(r["是我"]) == "1"}
    return sum(r["profile_id"] == str(pid) and r["matchID"] in me and str(r["是我"]) != "1" for r in records)


def fetch(pid):
    req = urllib.request.Request(API.format(pid), headers={"User-Agent": "aoe4-inferno-mates"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def fetch_relic(pid):
    req = urllib.request.Request(RELIC.format(pid), headers={"User-Agent": "aoe4-inferno-mates"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return {s["avatarstat_id"]: s["value"] for s in json.load(r).get("avatarStatsForProfile", [])}


def fmt_coop(stats):
    """合作各图在炼狱难度的奖牌数，以及打过的最高难度。"""
    best = max((d for k in range(MAPS) for d in range(TOP + 1) if 30000 + 8 * k + d in stats), default=None)
    if best is None:
        return "合作关卡：没有任何记录（新手）"
    count = {name: 0 for _, name in MEDALS}
    for k in range(MAPS):
        t = stats.get(30000 + 8 * k + TOP, 0)
        name = next((n for sec, n in MEDALS if t >= sec), None)
        if name:
            count[name] += 1
    medals = " ".join(f"{n}{c}" for n, c in count.items())
    return f"炼狱合作奖牌（共{MAPS}图）：{medals}   打过的最高难度：{DIFFS[best]}"


def fmt(player):
    """player = aoe4world 玩家资料；country 来自对方 Steam 资料，可能没填或乱填。"""
    modes = player.get("modes") or {}
    code = (player.get("country") or "").lower()
    parts = [f"地区：{COUNTRIES.get(code, code.upper() or '未填')}"]
    for key, label in MODES:
        v = modes.get(key)
        if v:
            parts.append(f"{label} {v['games_count']}局 胜率{v['win_rate']:.0f}% 连胜{v['streak']}")
        else:
            parts.append(f"{label} 无记录")
    return "   ".join(parts)


def run_gui():
    import tkinter as tk

    root = tk.Tk()
    root.title("炼狱队友")
    root.attributes("-topmost", True)
    label = tk.Label(root, text="等待开局…", justify="left", anchor="w", font=("Microsoft YaHei", 11), padx=10, pady=8)
    label.pack(fill="both", expand=True)
    tk.Button(root, text="打开战绩表（浏览器）", command=lambda: webbrowser.open(pathlib.Path(HTML_PATH).as_uri())).pack(pady=(0, 8))
    state = {"key": None, "rows": {}}

    def render(scenario, players):
        records = load_csv()
        lines = [summary(records), f"地图：{scenario}"]
        for name, pid, civ in players:
            n = together(records, pid)
            mates = f"  同局过 {n} 次" if n else ""
            lines.append(f"{name}（{CIVS.get(civ, civ)}）{mates}\n    {state['rows'].get(pid, '查询中…')}")
        label.config(text="\n".join(lines))

    def lookup(pid, scenario, players, key):
        rows = []
        for get, show in ((fetch, fmt), (fetch_relic, fmt_coop)):
            try:
                rows.append(show(get(pid)))
            except Exception as e:  # 网络或接口问题只影响这一行
                rows.append(f"查询失败：{e}")
        row = "\n    ".join(rows)
        def done():
            if state["key"] == key:
                state["rows"][pid] = row
                render(scenario, players)
        root.after(0, done)

    def poll():
        try:
            with open(LOG, encoding="utf-8", errors="replace") as f:
                text = f.read()
            scenario, players = parse_match(text)
            try:
                if save_new(parse_results(text)) or not os.path.exists(HTML_PATH):
                    write_html(load_csv())
                    if state["key"]:
                        render(*state["last"])  # 刚记了新的一局，刷新顶部统计
            except OSError as e:
                label.config(text=f"写不进记录文件：{e}")
        except OSError:
            scenario, players = None, []
            label.config(text=f"找不到日志：{LOG}")
        key = (scenario, tuple(p[1] for p in players))
        if players and key != state["key"]:
            state["key"], state["rows"], state["last"] = key, {}, (scenario, players)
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
    assert together(rec, 2002) == 1 and together(rec, 1001) == 0
    hp = path[:-4] + ".html"
    write_html(rec + [{"玩家": "<b>", "是我": "0", "结果": "负"}], hp)
    page = open(hp, encoding="utf-8").read()
    # 表头 1 行 + 2 局各 1 行局信息 + 3 个玩家行；不再有 地图/是我/经验 列
    assert "&lt;b&gt;" in page and page.count("<tr") == 6 and page.count('class="game"') == 2 and 'class="me"' in page
    assert not any(f"<th>{c}</th>" in page for c in ("地图", "是我", "经验", "profile_id", "matchID")), page
    assert "45分14秒" in page and "金牌" in page
    assert medal(2100) == "银" and medal(1499) == "无"
    print("self-test ok")


if __name__ == "__main__":
    self_test() if "--test" in sys.argv else run_gui()
