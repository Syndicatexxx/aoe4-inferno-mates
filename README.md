# 炼狱队友 · AoE4 Inferno Mates

帝国时代4「炼狱 / 炼狱合作」模式的队友战绩悬浮窗。进图后自动显示同局每个玩家的数据，用来判断队友是不是误入最高难度的新手。

每个玩家显示：

- 地区（取自对方 Steam 资料，只作参考）
- 炼狱合作、炼狱的场次 / 胜率 / 连胜
- 炼狱难度下合作 8 张图的金 / 银 / 铜牌数，以及打到过的最高难度

## record 分支：本地战绩记录

这个分支在原功能之外，每打完一局就把结算写进程序旁边的 `战绩记录.csv`（每局每个玩家一行）：日期、时间、地图、难度、玩家、文明、胜负、用时、奖牌、经验、击杀、生产/损失单位、建造/损失建筑、科技、技能次数、操作数、挂机秒数。窗口顶部显示自己的本地战绩（金/银/铜/其他），队友后面显示和你同局过几次。

只能记你自己打的局，而且要在游戏重启前记下（游戏每次启动都会覆盖日志）；窗口开着就会自动记。

## 使用

**exe 版（不用装 Python）**：到 [Releases](../../releases) 下载 `aoe4-inferno-mates.zip`，整个解压后双击 `炼狱队友.exe`（`_internal` 文件夹要和 exe 放在一起）。
没有数字签名，Windows 会提示“已保护你的电脑”：点「更多信息」→「仍要运行」。

**Python 版**：装好 Python 3（python.org 版自带 tkinter），双击 `mates.pyw`。自检：`python mates.pyw --test`。

## 原理

- 读游戏日志 `文档\My Games\Age of Empires IV\warnings.log` 中的 `GAME -- Human Player` 行，拿到同局玩家的 profile ID。
- 场次、胜率、地区：[aoe4world](https://aoe4world.com) 公开 API（`rogue` / `rogue_coop`）。
- 奖牌：Relic 官方公开统计 `GetAvatarStatForProfile`，合作关卡 k、难度 d 的记录用时（秒）在 stat `30000 + 8k + d`。

只读日志和公开接口，不读写游戏内存、不改游戏文件。

## 已知限制

- 拿不到队友的局外加点、文明等级：这些只在服务器或游戏内存里，没有公开接口。
- 地图编号和奖牌规则（25 / 35 / 45 分钟）按当前版本写死，游戏更新后可能需要调整。
- aoe4world 的数据有延迟。

与 Microsoft、Relic、World's Edge 无关。
