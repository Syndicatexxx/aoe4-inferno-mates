"""帝国时代4 炼狱/炼狱合作 队友战绩悬浮窗。
读游戏日志 warnings.log 里的 "GAME -- Human Player" 行拿到同局玩家 ID，再查 aoe4world 公开 API。
只读日志和公开接口，不碰游戏内存。双击运行；`python mates.pyw --test` 跑自检。
"""
import json
import os
import re
import sys
import threading
import urllib.request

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
DIFFS = ("最易", "简单", "中等", "困难", "极难", "专家", "疯狂", "炼狱")
MEDALS = ((2700, "金"), (2100, "银"), (1500, "铜"))  # 游戏奖牌列表：45/35/25 分钟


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
    state = {"key": None, "rows": {}}

    def render(scenario, players):
        lines = [f"地图：{scenario}"]
        for name, pid, civ in players:
            lines.append(f"{name}（{civ}）\n    {state['rows'].get(pid, '查询中…')}")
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
                scenario, players = parse_match(f.read())
        except OSError:
            scenario, players = None, []
            label.config(text=f"找不到日志：{LOG}")
        key = (scenario, tuple(p[1] for p in players))
        if players and key != state["key"]:
            state["key"], state["rows"] = key, {}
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
    print("self-test ok")


if __name__ == "__main__":
    self_test() if "--test" in sys.argv else run_gui()
