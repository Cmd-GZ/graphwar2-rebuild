#!/usr/bin/env python3
"""tools/frame_capture.py —— **一侧**的视觉帧采集器（`dispatch/94`，原版 / 我方同一套点击脚本）。

为什么写成"一个脚本跑完一整侧"：

* 本机的 bash 每条命令是一个**独立 PID namespace** ⇒ 后台 `nohup` 起的游戏在下一条命令里
  **不存在**（实测：窗口 id 还在、进程没了；frida 也看不到）。所以"起 Xvfb → 起游戏 → 点 → 截"
  必须在**同一个进程树**里完成；
* Xvfb 与采集器在同一进程树内共享 Unix socket。无需开放 X11 TCP 监听，也避免远程显示使 Vulkan 失效。
* 本机是 Wayland 会话（`DISPLAY=:0` / `WAYLAND_DISPLAY=wayland-1` 都在环境里）⇒ 不显式盖掉
  `DISPLAY`、不 `unset WAYLAND_DISPLAY`，Godot 会直接跑在 Wayland 上（窗口不在 Xvfb 里）；
* Vulkan 不可用 ⇒ 两路都回落 OpenGL3（日志里留证）；
* `import -window root` 在无合成器的 Xvfb 上是**全黑**的，必须按**窗口 id** 抓。

固定的东西（写死在 `fixtures/frame_diff_thresholds.txt` §1，本脚本只是执行者）：

    私有 Xvfb 1920x1160x24 (Unix socket) ｜ 游戏 `--resolution 1920x1160 --position 0,0`
    GLX/EGL 用 Mesa，Vulkan 设备和实际渲染器以两侧日志为准
    ImageMagick `import -window <id>` 取帧，每屏 3 帧、帧间隔 1.2 s

用法（两路各跑一次；产物 = PNG + `manifest.json` + 两侧日志）：

    python3 re/tools/frame_capture.py --side original --flow replay --seed-replays --out <可写目录>/orig --display-num 81
    python3 re/tools/frame_capture.py --side ours     --flow replay --seed-replays --out <可写目录>/mine --display-num 82

历史回放流程两次均拍暂停画面。另测障碍破坏时，两侧都加 `--obstacle-replay`，
各用新的输出目录。该模式实点播放，并在 manifest 中记录弹坑区域的两组 RGB 摘要。

`--side ours` 需要 `client/libgw2_rebuild.so` 已就位（`cargo build --features gdext-bindings`
之后拷进去），否则 gdext 类全空、界面起不来。

§T2（2026-11-24，`dispatch/T2` 消引擎版本混淆项）新增的三组开关
------------------------------------------------------------------
门槛一个数没改（仍是 `fixtures/frame_diff_thresholds.txt`）；本脚本只是多了一种"用哪个引擎跑"：

    --engine <bin>          我方侧引擎（默认 4.7.2 编辑器）
    --game-dir <dir>        原版游戏目录（默认自动探测工作区根）
    --snapshot <dir>        冻结回放快照（默认自动探测 `dist/gw2-replays-snapshot/replays`）
    --ours-mode {project,pck}
    --ours-pck-dir <dir>    pck 模式的部署目录（`<引擎同名>.pck` + `libgw2_rebuild.so`）

`pck` 模式为什么必须存在：**原版那份 4.7.0 二进制是 release export template**，编译时带了
`disable_path_overrides=yes` ⇒ `--path` / `--main-pack` / 位置参数 `project.godot` 全部被拒
（实测报错原文见 docs/06-verification.md (6-54.2)）。它只认"二进制旁边同名 .pck"这一种输入，也就是它自己
出货时的形态。所以用它跑我方工程的唯一办法是：4.7.2 编辑器 `--export-pack` 出 `<stem>.pck`，
把 4.7.0 模板拷成 `<stem>.x86_64`、`libgw2_rebuild.so` 一起放同目录。

**只观测**：不改游戏、不改客户端代码，只发 X 事件与截图。
"""
import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import time

from match_serve import ENDGAME_SHA, TURN_PREFIXES
from xvfb_screen import screen_args

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(os.path.dirname(HERE), 'fixtures')
MATCH_SERVER = os.path.join(HERE, 'match_serve.py')
MATCH_FLOWS = ('match', 'endgame', 'lobby', 'setup', 'connect', 'matchpop')


def _find_repo():
    """**被测量的那棵树** = 本脚本所在的 checkout（`<repo>/re/tools/frame_capture.py` ⇒ `<repo>`）。

    2026-11-26 修（t6 发现的真陷阱）：原来的第一判据是"从脚本位置向上第一个含
    `.reference/game` 的目录"。在 `git worktree` 里跑时，工作树本身**没有** `.reference/`
    （外部件是 gitignore 的，只在主 checkout 里）⇒ 会一路走到**主 checkout** ⇒
    `CLIENT` 指向**主 checkout 的 client/**，于是 `--side ours` **静默拍"没改过的那份客户端"**，
    而报告里看不出任何异常（数字"稳定不变"反而像是改动没生效）。

    现在：**被测树 = 脚本自己所在的 checkout**；外部件另用 `_find_external()` 向上找。
    "测哪棵树"与"外部件在哪"是两个概念，别混。
    """
    d = HERE
    for _ in range(12):
        if os.path.isfile(os.path.join(d, 'client', 'project.godot')):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return os.path.dirname(os.path.dirname(HERE))


def _find_external():
    """外部件（原版三件套 / 冻结回放 / 引擎）所在的树：优先查本树或 git common-dir `.reference/`。

    主 checkout 与 `git worktree` 共享同一份 `.reference/`（工作树里通常没有，就沿 git
    common-dir 或父目录走到主 checkout）。找不到就退回被测树本身。
    """
    from pathlib import Path
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    from ref_paths import resolve_reference_dir

    repo = _find_repo()
    ref_dir = resolve_reference_dir(Path(repo))
    if ref_dir.is_dir():
        return str(ref_dir.parent)
    d = HERE
    for _ in range(12):
        if os.path.isdir(os.path.join(d, '.reference')):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return repo


def _find_ws():
    """工作区根 = 含原版 `Graphwar.x86_64` 的目录（向上最多 12 层）。

    **T2 起才需要**：94 号那一轮原版三件套在 `<ws>/.reference/game/`，现在它们直接躺在
    工作区根（`Graphwar.x86_64` / `Graphwar.pck` / `libgraphwarrust.so`），4.7.2 编辑器在
    `<ws>/tools/`，冻结回放在 `<ws>/dist/gw2-replays-snapshot/replays/`。
    """
    d = HERE
    for _ in range(12):
        if os.path.exists(os.path.join(d, 'Graphwar.x86_64')):
            return d
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return os.path.dirname(os.path.dirname(HERE))


def _first_existing(*cands):
    for c in cands:
        if c and os.path.exists(c):
            return c
    return cands[0] if cands else ''


REPO = _find_repo()          # ← 被测树（`CLIENT = <REPO>/client`）
_EXT = _find_external()      # ← 外部件所在的树（通常 = 主 checkout）
_WS = _find_ws()

# 三件路径都可以被「环境变量」或「命令行参数」覆盖（`--engine` / `--game-dir` / `--snapshot`）：
#   GW2_GAME_DIR  原版游戏目录（内有 Graphwar.x86_64 + Graphwar.pck + libgraphwarrust.so）
#   GW2_ENGINE    「我方」侧默认用的引擎二进制（4.7.2 编辑器；4.7.0 由 --engine 显式指定）
#   GW2_SNAPSHOT  冻结回放快照目录（回放屏的"固定局面"，见 fixtures/frame_diff_thresholds_amend1.txt §2）
GAME_DIR = _first_existing(os.environ.get('GW2_GAME_DIR', ''),
                           os.path.join(REPO, '.reference', 'game'),
                           os.path.join(_EXT, '.reference', 'game'),
                           _WS)
GODOT = _first_existing(os.environ.get('GW2_ENGINE', ''),
                        os.path.join(REPO, '.reference', 'godot',
                                     'Godot_v4.7.2-stable_linux.x86_64'),
                        os.path.join(_EXT, '.reference', 'godot',
                                     'Godot_v4.7.2-stable_linux.x86_64'),
                        os.path.join(_WS, 'tools', 'Godot_v4.7.2-stable_linux.x86_64'))
# 冻结快照的落点：94 号在 `.reference/replays/gw2-replays-snapshot/replays`，现在在 `dist/` 下同名目录
SNAPSHOT = _first_existing(os.environ.get('GW2_SNAPSHOT', ''),
                           os.path.join(REPO, '.reference', 'replays',
                                        'gw2-replays-snapshot', 'replays'),
                           os.path.join(_EXT, '.reference', 'replays',
                                        'gw2-replays-snapshot', 'replays'),
                           os.path.join(_WS, 'dist', 'gw2-replays-snapshot', 'replays'))
CLIENT = os.path.join(REPO, 'client')

# ── 1920x1160 下的点击坐标（两路**同一串**；来自原版实测帧，见 docs/06-verification.md (6-33 / 6-52)）──────
CAMPAIGN_BTN = (534, 629)     # 主菜单 Campaign
LEVEL_NODE_0 = (241, 228)     # 关卡网格第 0 关（蛇形编号从左上起）
START_BTN = (1074, 1009)      # 关卡弹窗 Start
KEY_X = (1625, 730)           # 表达式键盘上的 `x`
FIRE_BTN = (1855, 55)         # Fire!（**long_press**：必须 mousedown→sleep→mouseup）

FRAMES_PER_SCREEN = 3
FRAME_GAP_S = 1.2

# ── T8（`--flow match`）：**对局屏**的两屏。局面由 `tools/match_serve.py` 钉死，两侧同一份剧本 ──
# 主菜单 "Play"（进 LAN 大厅）：`docs/06-verification.md` (6-48.8) 的点击串里那一发 `c 1344 622`（原版真机实测）。
# 我方主菜单与原版**整屏 0 像素差**（`docs/06-verification.md` (6-53.0) ①）⇒ 同一个坐标。
MENU_PLAY = (1344, 622)
# LAN 列表第 1 行的 `Join`：`docs/06-verification.md` (6-48.2) ① 量出来的原版坐标（1920×1160 的 (1842, 209)）。
# 我方这一个流**实测也用同一格**（T8：`--side ours` 一发点中，服务器 t=7.548 s 收到
# `NewConnectionRequest`；见 `docs/06-verification.md` (6-60.3)）⇒ 两侧同一串坐标，不分开配。
LAN_JOIN_ROW1 = {'original': (1842, 209), 'ours': (1842, 209)}
# S8 的等待：phase2 触发后服务器还要等 `[meta] phase_gap_s`(1.0 s) 才发那 8 帧，
# 再等 5.0 s 让服务端 tick 轴走过 `FunctionActive.active_tick=615`、弹道长出来
# （**这条等待是必要的**：1.6 s 时 client tick 还没到 615，S8 里看不到弹道，见 docs/06-verification.md (6-60.2.1)）。
# 两侧同一条时间线 ⇒ 相位差只来自各自动画实现，噪声地板会量它。
MATCH_PLAY_WAIT = 5.0

# ── T18（`--flow endgame`）：结算弹窗（`fixtures/frame_endgame_events.txt` 预注册）──────────
# 主菜单 Play / LAN 第 1 行 Join / phase2 的等待**全部复用上面 `--flow match` 那串常量**：
# 结算是「对局屏再往前走一步」，前面那两屏必须与 T8 逐字节同条件（否则就不是同一台戏了）。
# S9（`endgame_popup`）的等待：phase3 触发后服务器还要等 `[meta] phase_gap_s`(1.0 s) 才发那 20 帧，
# 其中最后三帧是收场（`LifeInfo{232,false}` → `TurnCountInfo{2}` → `GameStateInfo{EndingGame}`）。
# 20 帧 × `--frame-gap`(0.02 s) ≈ 0.4 s ⇒ 1.0 + 0.4 ≈ 1.4 s 后结算已经落地；
# 再等 `ENDGAME_WAIT` 秒让弹窗画完 / 让"等弹道落地才亮弹窗"那条路也走完
# （第二发的 `active_tick=1550`、命中/爆炸 `start_tick=2169/2216` 都在服务端 tick 轴上，
#  从 phase3 的 tick 基准 1485 起按 60 Hz 走 ⇒ tick 2169 大约在 phase3 开始后 11.4 s）。
# 取 14 s：既覆盖"立即亮"，也覆盖"等第二发落地（tick 2216 ≈ 12.2 s）才亮"。
# 两侧**完全同一条时间线**，所以这不会给对拍加偏向；它只是让某一侧"还没亮"变成"两侧都亮"。
ENDGAME_WAIT = 14.0
# 服务器在**发完最后一个相位之后**还要把连接留着多久（`match_serve.py --collect`）。
# 为什么必须有这一条：`match_serve` 的默认 `--collect` 是 8 s，发完 phase3 之后 8 s 就
# `conn.close()`。我方客户端把「对端关连接」翻成 `disconnected` ⇒ 弹 `DisconnectedPopUp`，
# 于是 14 s 后拍到的是**断线弹窗**而不是结算屏 —— 那是**管线造成的**假象，不是被测行为。
# 真服务器在结算后会等客户端自己走，所以这里把连接留到采集结束之后（120 s）。
# ⚠️ 这条对两侧**同值**（同一个服务器脚本、同一条时间线），不是给我方开小灶：
#    原版侧在 collect=8 s 那次跑里结算弹窗照样留着（`docs/06-verification.md` (6-68) 有对照）。
ENDGAME_SERVER_COLLECT = 120.0

# ── 增补 1（`fixtures/frame_diff_thresholds_amend1.txt` §3）：用冻结回放当"固定局面" ──
REPLAYS_BTN = (1343, 749)          # 主菜单 Replays
# 回放列表第 1 行（局面 `1793897298`，Level 0）的播放键。
# 原版那个点是 94 号那次量的；我方这个点是 T5 改版后量的 —— 行版式本轮已与原版对齐
# （`docs/06-verification.md` (6-56)：S2 整屏 0 像素差），所以两者现在其实是同一个位置
# （真帧 ▶ 矩形 1780..1846 × 100..166，中心 (1813,133)）；保留两个键只是为了不改旧记录。
REPLAY_ROW1_PLAY = {'original': (1805, 132), 'ours': (1813, 133)}
REPLAY_END_WAIT = 45.0             # 历史基线在暂停状态下等 45 秒，未点播放
OBSTACLE_REPLAY = '1783413739'
OBSTACLE_SHA256 = '5ec7233c790be737122abd942553815d98254c2353ec2accd05a49011d749cb3'

# 冻结快照里的两份回放（**只拷、不改**；快照本身是全仓库三轴数字的分母，禁止往里写）
SNAPSHOT_REPLAYS = ['1793897298', '1783255495']

# ── T20（`--flow lobby/player/setup/connect/matchpop/level`，2026-11-26）──────────────
# **剩余 13 屏**的点击坐标，全部是 1920×1160 窗口内绝对像素。预注册与"每屏期望"在
# `fixtures/frame_rest_targets.txt`（§1 的表），判据仍是 `fixtures/frame_diff_thresholds.txt`
# （sha256 9cc9fcda…）§3 —— **门槛一个数没改**。
# 每条坐标后面注明来源：既有常量 / 既有文档里的真机点击串 / **本轮从原版真帧量出来的**。
LAN_CREATE_GAME = (765, 1107)    # LAN 大厅底排 " Create Game "（边框 535..995 × 1063..1152，本轮量）
LAN_JOIN_IP = (1192, 1107)       # LAN 大厅底排 " Join IP "（边框 1000..1383，本轮量）
LAN_TAB_GLOBAL = (1480, 50)      # 顶部 "Global" 页签（右半 1048..1907，本轮量）
GAMESETUP_ADD_BOT = (1646, 989)  # GameSetup 底排第五格 = 加 Bot（1574..1718 × 923..1055，本轮量）
ADDBOT_CANCEL = (960, 1006)      # AddBotPopUp 面板下方 " Cancel "（870..1051 × 975..1038，本轮量）
JOINIP_EDIT = (900, 530)         # JoinIpPopUp 的 Ip 输入框（347..1665 × 495..564，本轮量）
JOINIP_JOIN = (1065, 728)        # JoinIpPopUp 的 " Join "（971..1158 × 697..760，本轮量）
CONNECTING_CANCEL = (851, 728)   # ConnectingPopUp 的 " Cancel "（同上一行口径，本轮量）
PLAY_CHAT = (1013, 48)           # 对局屏顶栏第 3 颗开关 = 聊天（941..1086 × 0..95，本轮量）
PLAY_BACK = (73, 48)             # 对局屏左上返回键（0..145 × 0..95，本轮量）
CONFIRM_NO = (764, 703)          # 退出确认框的 " No "（面板 482..1437 × 386..768 内，本轮量）
PLAYER_BTN = (536, 749)          # 主菜单 CharacterButton → PlayerScreen（docs/16 §7.5.1 真机点击串）
PLAYER_TAB_SKINS = (150, 150)    # 玩家页 Skins 页签（进屏默认就是它 ⇒ 本 flow 不需要点）
PLAYER_TAB_FACES = (470, 150)    # 玩家页 Faces 页签（docs/16 §7.5.1 真机点击串）
PLAYER_TAB_HATS = (790, 150)     # 玩家页 Hats 页签（第三个页签，本轮量）
# `--flow connect` 的两个地址（预注册 §1.4）：有静默监听 ⇒ 停在 Connecting；没人听 ⇒ 立刻 Disconnected
CONNECT_SILENT_PORT = 46799
CONNECT_SILENT_ADDRESS = '127.0.0.1:%d' % CONNECT_SILENT_PORT
CONNECT_DEAD_ADDRESS = '127.0.0.1:1'


def silent_listener_source():
    """`--flow connect` 专用子进程源码：**只 accept、不发任何字节**的 TCP 监听。

    为什么需要它：`ConnectingPopUp` 只有在"连上了但还没握手完"时才停在屏幕上；
    没有监听就立刻被拒（直接跳 Disconnected），有真服务器就又太快握手完成。
    它只是**环境**，两侧同一份；不碰被测代码。
    """
    return (
        'import socket, sys, time\n'
        'srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n'
        "srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
        "srv.bind(('127.0.0.1', int(sys.argv[1])))\n"
        'srv.listen(8)\n'
        "print('listening', flush=True)\n"
        'conns = []\n'
        'while True:\n'
        '    try:\n'
        '        c, _ = srv.accept()\n'
        '        conns.append(c)\n'      # 收下就攥着，**不读也不写**
        '    except OSError:\n'
        '        time.sleep(0.1)\n')


def start_silent_listener(port, out, log_path=None):
    """起静默 TCP 监听子进程（同一个进程树：本机逐命令 PID namespace，见文件头）。"""
    log_path = log_path or os.path.join(out, 'silent_listener.log')
    f = open(log_path, 'wb')
    proc = subprocess.Popen([sys.executable, '-u', '-c', silent_listener_source(), str(port)],
                            stdout=f, stderr=subprocess.STDOUT)
    return proc, (log_path, f)


def wait_listening(log_path, seconds=10.0):
    """等静默监听把 `listening` 写进日志（= 端口已经在听）。"""
    t0 = time.time()
    while time.time() - t0 < seconds:
        if os.path.exists(log_path):
            try:
                with open(log_path, encoding='utf-8', errors='replace') as f:
                    if 'listening' in f.read():
                        return True
            except OSError:
                pass
        time.sleep(0.1)
    return False


def wait_tcp_port_free(port, seconds=30.0):
    """等 `127.0.0.1:<port>` 不再有人 listen（**T20 新 flow 专用**）。

    为什么需要：连续跑两条都要起 `tools/match_serve.py` 的 flow 时，上一条收摊的 SIGTERM
    到内核真正释放监听之间有一个很短的窗口 ⇒ 下一条会 `OSError: [Errno 98] Address already
    in use` 而**静默**变成"服务器起不来"（本轮实测踩过：`setup`/`connect` 两条连跑时）。
    既有 `--flow match` 的行为一位不动，这个等待只加在 T20 新增的 flow 上。
    """
    import socket as _socket
    t0 = time.time()
    while time.time() - t0 < seconds:
        s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
        s.settimeout(0.3)
        try:
            if s.connect_ex(('127.0.0.1', port)) != 0:
                return True          # 连不上 ⇒ 没人在听 ⇒ 端口空着
        finally:
            s.close()
        time.sleep(0.2)
    return False


def kill_proc(proc, name='子进程'):
    """SIGTERM → 等 10 s → SIGKILL；返回它有没有被收掉。"""
    if proc is None:
        return True
    try:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=10)
            except Exception:  # noqa: BLE001
                proc.kill()
                try:
                    proc.wait(timeout=5)
                except Exception:  # noqa: BLE001
                    pass
    except Exception as e:  # noqa: BLE001
        log('收%s失败：%s' % (name, e))
        return False
    return proc.poll() is not None


def snapshot_dir(override=None):
    """冻结快照回放目录（**只读**；显式 `--snapshot` > 环境变量 > 两个已知落点）。"""
    if override:
        return os.path.abspath(override)
    return SNAPSHOT


def user_replays_dir(side, home):
    """两侧各自的 `user://replays`。

    ⚠️ **本脚本给两侧都设了 `XDG_DATA_HOME=<home>/data`，原版也是 Godot 4.7**
    （不是 3.x）⇒ 它的 `user://` 落在 `<home>/data/godot/app_userdata/Graphwar/`，
    **不是** `~/.local/share/...`。第一跑就踩了：把回放拷进 `~/.local/share/...`，
    原版回放列表**空**（列表屏 0 行），于是 S2/S3/S4 全成了"跟空列表比"。
    """
    if side == 'original':
        return os.path.join(home, 'data', 'godot', 'app_userdata',
                            'Graphwar', 'replays')
    return os.path.join(home, 'data', 'godot', 'app_userdata',
                        'Graphwar II — Client Rebuild', 'replays')


def legacy_replays_dir(side, home):
    """另一种可能的落点（原版不设 XDG 时在 `~/.local/share`）——两边都拷一份，稳妥。"""
    if side != 'original':
        return None
    return os.path.join(home, '.local', 'share', 'godot', 'app_userdata',
                        'Graphwar', 'replays')


def file_digest(path):
    with open(path, 'rb') as source:
        return hashlib.sha256(source.read()).hexdigest()


def frozen_digests(names):
    with open(os.path.join(FIXTURES, 'guardrails.json'), encoding='utf-8') as fp:
        rows = json.load(fp)['corpus']['files']
    hashes = {name: digest for digest, name in (row.split('  ', 1) for row in rows)}
    return {name: hashes[name] for name in names}


def seed_replays(side, home, snapshot=None, names=SNAPSHOT_REPLAYS, *, expected=None):
    """把指定的回放拷进该侧的 user://replays。默认使用快照中的两份固定样本。"""
    names = list(names)
    if not names or len(names) != len(set(names)) or not all(n.isdecimal() for n in names):
        raise ValueError('expected distinct replay names')
    if expected is None and names in (SNAPSHOT_REPLAYS, [OBSTACLE_REPLAY]):
        expected = frozen_digests(names)
    src = snapshot_dir(snapshot)
    dirs = [user_replays_dir(side, home)]
    legacy = legacy_replays_dir(side, home)
    if legacy:
        dirs.append(legacy)
    if expected is not None:
        for d in dirs:
            if os.path.isdir(d) and os.listdir(d):
                raise ValueError('需要空的回放目录，避免首行选到其他文件')
        if {n: file_digest(os.path.join(src, n)) for n in names} != expected:
            raise ValueError('回放内容与冻结快照不符')
    got = []
    for name in names:
        p = os.path.join(src, name)
        if not os.path.exists(p):
            raise RuntimeError('冻结快照里找不到回放 %s' % p)
        for d in dirs:
            os.makedirs(d, exist_ok=True)
            shutil.copy2(p, os.path.join(d, name))
        got.append(name)
    if expected is not None:
        for d in dirs:
            if (set(os.listdir(d)) != set(names) or
                    {n: file_digest(os.path.join(d, n)) for n in names} != expected):
                raise ValueError('回放目录内容与冻结快照不符')
    return got


def count_phases(fixture_path):
    """fixture 里有几个 `[phaseN:屏名]` 小节 = 服务器要发几个相位（T18：`--flow endgame` 用）。"""
    with open(fixture_path, encoding='utf-8') as f:
        return sum(1 for ln in f if ln.lstrip().startswith('[phase'))


def obstacle_samples(frames_dir):
    """Record every frame at both impact sites. A second paused capture must fail."""
    from PIL import Image

    samples = {}
    for screen in ('replay_play', 'replay_end'):
        for i in range(1, FRAMES_PER_SCREEN + 1):
            with Image.open(os.path.join(frames_dir, '%s_%d.png' % (screen, i))) as image:
                if image.size != (1920, 1160):
                    raise ValueError('obstacle samples require 1920x1160')
                for x, y in ((363, 527), (1429, 835)):
                    rect = image.crop((x - 24, y - 24, x + 24, y + 24)).convert('RGB')
                    row = samples.setdefault('%d,%d' % (x, y), {})
                    pixels = rect.tobytes()
                    if row.setdefault(screen, pixels) != pixels:
                        raise ValueError(f'unstable obstacle at {x},{y} in {screen}')
    for center, row in samples.items():
        before, after = row['replay_play'], row['replay_end']
        changed = sum(before[i:i+3] != after[i:i+3] for i in range(0, len(before), 3))
        cleared = any(a == 0 and b >= 220 for a, b in zip(before, after))
        if not cleared or any(a > b for a, b in zip(before, after)):
            raise ValueError(f'expected the obstacle to clear at {center}')
        samples[center] = {'changed': changed, 'loaded': hashlib.sha256(before).hexdigest(),
                           'played': hashlib.sha256(after).hexdigest()}
    return samples


def steps_for(flow, side, endgame_wait=None, obstacle_replay=False):
    """返回 [(屏名, [ ('click', xy, settle) | ('hold', xy, hold, settle) | ('wait', s) | ('trigger', i) ])]。"""
    if flow == 'campaign':
        return [
            ('menu', []),
            ('prep', [
                ('click', CAMPAIGN_BTN, 1.5),
                ('click', LEVEL_NODE_0, 1.5),
                ('click', START_BTN, 3.0),
            ]),
            ('shot', [
                ('click', KEY_X, 0.6),
                ('hold', FIRE_BTN, 2.0, 6.0),
            ]),
        ]
    if flow == 'static':
        # §T6（2026-11-26）：**纯静态两屏** —— 主菜单点 Campaign 之后的战役选择屏，再点关卡 0
        # 之后的关卡说明弹窗。不含棋盘局面/骰子/tick ⇒ 不需要固定局面、不需要 `--seed-replays`；
        # 坐标沿用既有常量（`CAMPAIGN_BTN` / `LEVEL_NODE_0`，来自原版实测帧 docs/06-verification.md (6-33/6-52)）。
        # 点击后各等 2.0 s（`fixtures/static_screens_targets.txt` §2 预注册）；每屏仍 3 帧。
        # ⚠️ 不点 `START_BTN`：那一步才进对局。
        return [
            ('campaign', [('click', CAMPAIGN_BTN, 2.0)]),
            ('level_popup', [('click', LEVEL_NODE_0, 2.0)]),
        ]
    if flow == 'replay':
        return [
            ('menu', []),
            ('replay_lobby', [('click', REPLAYS_BTN, 2.0)]),
            ('replay_play', [('click', REPLAY_ROW1_PLAY[side], 2.0)]),
            ('replay_end', [('click', (149, 629), 9.0)] if obstacle_replay else [('wait', REPLAY_END_WAIT)]),
        ]
    if flow == 'match':
        # §T8（2026-11-26）：**对局屏两屏**（`fixtures/frame_match_events.txt` 预注册）。
        # 服务器由本脚本起（同一个进程树：本机逐命令 PID namespace，见文件头 §53.7 第 2 条）。
        # 点法：主菜单 Play → LAN 大厅（服务器在灌 UDP 房间记录）→ 点第 1 行 Join →
        # 服务器按剧本发 phase1 ⇒ 进对局屏（S7）⇒ 拍 3 帧 ⇒ `trigger` 让服务器发 phase2
        # ⇒ 进对局中（S8）⇒ 拍 3 帧。
        return [
            ('match_ready', [
                ('click', MENU_PLAY, 2.5),
                ('click', LAN_JOIN_ROW1[side], 3.0),
            ]),
            ('match_play', [
                ('trigger', None),
                ('wait', MATCH_PLAY_WAIT),
            ]),
        ]
    if flow == 'endgame':
        # §T18（2026-11-26）：**结算弹窗**（`fixtures/frame_endgame_events.txt` 预注册）。
        # 前两屏与 `--flow match` **同一条点击串、同一份 phase1/phase2 字节**（fixture 里那两节
        # 与 `frame_match_events.txt` 逐字节相同）⇒ match_ready/match_play 是本轮的**对照**：
        # 它们必须复现 T8 的数字，否则说明管线被改坏了、endgame 那屏的数字也不可信。
        # 第三屏 = phase3 那 20 帧（第二回合 + 第二发 + 靶子死 + `EndingGame`）之后。
        return [
            ('match_ready', [
                ('click', MENU_PLAY, 2.5),
                ('click', LAN_JOIN_ROW1[side], 3.0),
            ]),
            ('match_play', [
                ('trigger', None),
                ('wait', MATCH_PLAY_WAIT),
            ]),
            ('endgame_popup', [
                ('trigger', 1),                      # 第 2 个触发文件 = phase3
                ('wait', ENDGAME_WAIT if endgame_wait is None else float(endgame_wait)),
            ]),
        ]
    # ── T20（2026-11-26）：**剩余 13 屏**，预注册 = `fixtures/frame_rest_targets.txt` §1 ──
    # 既有四支（campaign/replay/static/match）以上/以下**一行未改**；下面全是新增分支。
    if flow == 'lobby':
        # §1.1：LAN 大厅两页。房间行是服务端数据 ⇒ 由本脚本起一条**固定**的 UDP 房间广播
        # （`tools/match_serve.py` + `fixtures/frame_match_events.txt` 的 `[meta] room=`，只读）。
        return [
            ('lan_lobby_local', [('click', MENU_PLAY, 3.0)]),
            # ⚠️ settle 1.5 s → 3.0 s：预注册 §1.1 写的是 1.5 s，实测原版切到 Global 页之后
            # 四行要**过 1.5 s 才画全**（第 1 帧与第 2/3 帧差 39 681 px，第 2/3 帧互相逐字节相同）
            # ⇒ 拍早了会拿"还没画完"的帧去比。判据一个数没改，只是等到屏稳定。
            ('lan_lobby_global', [('click', LAN_TAB_GLOBAL, 3.0)]),
        ]
    if flow == 'player-edit':
        # Click a registered button in each tab, then check the reopened page.
        return [
            ('before_edit', [('click', PLAYER_BTN, 2.0)]),
            ('skin_pink', [('click', (480, 365), 1.0)]),
            ('face_blue_eyes', [('click', PLAYER_TAB_FACES, 1.0), ('click', (480, 365), 1.0)]),
            ('hat_mohawk', [('click', PLAYER_TAB_HATS, 1.0), ('click', (780, 365), 1.0)]),
            ('after_edit', [('click', (70, 48), 1.0), ('click', PLAYER_BTN, 1.5)]),
        ]
    if flow == 'player':
        # §1.2：玩家选择/商店三页（Skins 是进屏默认页 ⇒ 不需要点）
        return [
            ('player_skins', [('click', PLAYER_BTN, 2.0)]),
            ('player_faces', [('click', PLAYER_TAB_FACES, 1.5)]),
            ('player_hats', [('click', PLAYER_TAB_HATS, 1.5)]),
        ]
    if flow == 'setup':
        # §1.3：建房 → 对局设置屏；再点底排"加 Bot"格 → AddBotPopUp
        return [
            ('game_setup', [('click', MENU_PLAY, 2.5), ('click', LAN_CREATE_GAME, 2.5)]),
            ('add_bot', [('click', GAMESETUP_ADD_BOT, 2.0)]),
        ]
    if flow == 'connect':
        # §1.4：三个连接弹窗。`ConnectingPopUp` 靠"静默 TCP 监听"停在屏幕上；
        # `DisconnectedPopUp` 靠"没人听的端口"立刻被拒。点回来之前先 `ctrl+a` 清空输入框
        # （原版**不会**自己清 —— 探路实测：重开 JoinIpPopUp 时上一次的地址还在）。
        return [
            ('join_ip', [('click', MENU_PLAY, 2.5), ('click', LAN_JOIN_IP, 2.0)]),
            ('connecting', [
                ('click', JOINIP_EDIT, 0.6),
                ('type', CONNECT_SILENT_ADDRESS),
                ('click', JOINIP_JOIN, 2.5),
            ]),
            ('disconnected', [
                ('click', CONNECTING_CANCEL, 2.0),
                ('click', LAN_JOIN_IP, 2.0),
                ('click', JOINIP_EDIT, 0.6),
                ('key', 'ctrl+a'),
                ('type', CONNECT_DEAD_ADDRESS),
                ('click', JOINIP_JOIN, 3.0),
            ]),
        ]
    if flow == 'matchpop':
        # §1.5：对局中才会出现的那两个弹窗。服务器由本脚本起（同 `--flow match`），
        # 但**不 touch 触发文件** ⇒ 一直停在 S7 准备态，弹窗期间底图不会突然开火。
        # ⚠️ 次序与预注册 §1.5 相反（**先退出框、再聊天框**）：预注册写的是"先开聊天再点返回"，
        # 去采集时发现**我方 ChatPopUp 是整屏浮层、盖住了顶栏那颗开关** ⇒ 同一串点击在原版
        # 能把聊天关掉、在我方关不掉（这一条本身是发现，写进 docs/06-verification.md (6-69)）。改成"退出框先拍，
        # 关掉它（No）之后再开聊天" ⇒ 两侧同一串点击都能走通。判据与期望值一个没改。
        return [
            ('confirm_exit', [
                ('click', MENU_PLAY, 2.5),
                ('click', LAN_JOIN_ROW1[side], 4.0),
                ('click', PLAY_BACK, 2.0),
            ]),
            ('chat_popup', [
                ('click', CONFIRM_NO, 1.5),      # 关掉退出确认框（" No "）
                ('click', PLAY_CHAT, 2.5),
            ]),
        ]
    if flow == 'level':
        # §1.6：关卡弹窗（= 既有 `--flow static` 的 `level_popup`，同一个 .tscn）。
        # 两个坐标都是既有常量；本轮重复采一次只为 13 屏口径一致（static 分支不改）。
        return [
            ('join_level_popup', [('click', CAMPAIGN_BTN, 2.0), ('click', LEVEL_NODE_0, 2.0)]),
        ]
    raise SystemExit('未知 flow: %s' % flow)

MESA_ENV = {
    '__EGL_VENDOR_LIBRARY_FILENAMES': '/usr/share/glvnd/egl_vendor.d/50_mesa.json',
    'LIBGLX_VENDOR_LIBRARY_NAME': 'mesa',
    'LIBGL_ALWAYS_SOFTWARE': '1',
    'GALLIUM_DRIVER': 'llvmpipe',
}


def log(msg):
    print('[frame_capture] %s' % msg, file=sys.stderr, flush=True)


def run(cmd, env, timeout=30, check=False):
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=timeout)
    if check and p.returncode != 0:
        raise RuntimeError('%s -> rc=%d %s' % (cmd, p.returncode, p.stderr[-400:]))
    return p


def wait_display(display, env, seconds=20.0):
    """等 Xvfb 能连上（`xdotool getdisplaygeometry` 成功即算起来）。"""
    env = dict(env, DISPLAY=display)
    t0 = time.time()
    while time.time() - t0 < seconds:
        p = run(['xdotool', 'getdisplaygeometry'], env)
        if p.returncode == 0:
            return True
        time.sleep(0.2)
    return False


def wait_window(display, env, pattern, seconds=40.0):
    """等游戏窗口出现；返回窗口 id（`xdotool search --name`）。"""
    env = dict(env, DISPLAY=display)
    t0 = time.time()
    while time.time() - t0 < seconds:
        p = run(['xdotool', 'search', '--name', pattern], env)
        ids = p.stdout.split()
        if ids:
            return ids[-1]
        time.sleep(0.25)
    return None


def window_geometry(win, env):
    p = run(['xdotool', 'getwindowgeometry', '--shell', win], env)
    geo = {}
    for line in p.stdout.splitlines():
        if '=' in line:
            k, v = line.split('=', 1)
            geo[k] = v
    return geo


def xdo(env, *args, timeout=20):
    return run(['xdotool'] + list(args), env, timeout=timeout)


def click(env, xy, settle):
    x, y = xy
    xdo(env, 'mousemove', str(x), str(y))
    time.sleep(0.15)
    xdo(env, 'click', '1')
    time.sleep(settle)


def hold(env, xy, hold_s, settle):
    x, y = xy
    xdo(env, 'mousemove', str(x), str(y))
    time.sleep(0.15)
    xdo(env, 'mousedown', '1')
    time.sleep(hold_s)
    xdo(env, 'mouseup', '1')
    time.sleep(settle)


def snap(env, win, path):
    p = run(['import', '-window', win, path], env, timeout=60)
    if p.returncode != 0 or not os.path.exists(path):
        raise RuntimeError('import 失败: %s' % p.stderr[-400:])
    with open(path, 'rb') as f:
        data = f.read()
    return {'file': os.path.basename(path), 'sha256': hashlib.sha256(data).hexdigest(),
            'bytes': len(data)}


def start_xvfb(num, log_path):
    env = dict(os.environ, **MESA_ENV)
    env.pop('WAYLAND_DISPLAY', None)
    display = ':%d' % num
    if os.path.exists('/tmp/.X11-unix/X%d' % num) or os.path.exists('/tmp/.X%d-lock' % num):
        raise RuntimeError('显示器 %s 已被占用，请更换 --display-num' % display)
    f = open(log_path, 'wb')
    proc = subprocess.Popen(
        ['Xvfb', ':%d' % num, *screen_args(),
         '-nolisten', 'tcp'],
        stdout=f, stderr=subprocess.STDOUT, env=env)
    return proc, display, env, f


def engine_version(binary):
    """跑 `<引擎> --version` 拿版本串（**留证用**：本轮的重点就是引擎版本）。"""
    try:
        p = subprocess.run([binary, '--version'], capture_output=True, text=True, timeout=30)
        out = (p.stdout or '').strip().splitlines()
        return out[0].strip() if out else ''
    except Exception:  # noqa: BLE001
        return ''


def start_game(side, display, home, log_path, extra_args, engine=None, game_dir=None,
               ours_mode='project', ours_pck_dir=None, client=None):
    """起游戏。`ours` 侧有两种部署形态（**本轮新增第二种，见文件头 §T2**）：

    * `project`（94 号那种）= `godot --path client`，需要带编辑器功能的引擎（4.7.2 编辑器）；
    * `pck` = 导出模板 + 同名 `.pck`。**原版那份 4.7.0 二进制是 release export template，
      编进了 `disable_path_overrides=yes`**（`--path` / `--main-pack` / 位置参数全被拒），
      所以想让它跑我方工程，只有这一条合法路子：把工程导出成 `<basename>.pck` 放在
      二进制旁边（`<basename>.x86_64` + `<basename>.pck` + `libgw2_rebuild.so` 三件同目录）。
    """
    # Follow each project's desktop default. Only explicit compatibility runs
    # use software GL. Forcing it on the rebuild disables 2D MSAA on GLES3.
    env = os.environ.copy()
    if 'opengl3' in extra_args or 'gl_compatibility' in extra_args:
        env.update(MESA_ENV)
    env.pop('WAYLAND_DISPLAY', None)
    env['DISPLAY'] = display
    env['HOME'] = home
    if side == 'original':
        gdir = os.path.abspath(game_dir or GAME_DIR)
        env['XDG_DATA_HOME'] = os.path.join(home, 'data')
        env['XDG_CACHE_HOME'] = os.path.join(home, 'cache')
        env['XDG_CONFIG_HOME'] = os.path.join(home, 'config')
        argv = [os.path.join(gdir, 'Graphwar.x86_64'),
                '--resolution', '1920x1160', '--position', '0,0'] + extra_args
        cwd = gdir
        title = 'Graphwar'
    else:
        eng = os.path.abspath(engine or GODOT)
        env['XDG_DATA_HOME'] = os.path.join(home, 'data')
        env['XDG_CACHE_HOME'] = os.path.join(home, 'cache')
        env['XDG_CONFIG_HOME'] = os.path.join(home, 'config')
        if ours_mode == 'pck':
            cwd = os.path.abspath(ours_pck_dir or '')
            if not os.path.isdir(cwd):
                raise RuntimeError('--ours-mode pck 需要 --ours-pck-dir（放 <basename>.pck 的目录）')
            base = os.path.basename(eng)
            stem = base[:-len('.x86_64')] if base.endswith('.x86_64') else base
            if not os.path.exists(os.path.join(cwd, stem + '.pck')):
                raise RuntimeError('%s/%s.pck 不存在（导出模板只认"二进制同名 .pck"）' % (cwd, stem))
            argv = [eng,
                    '--resolution', '1920x1160', '--position', '0,0'] + extra_args
        else:
            cwd = client or CLIENT
            argv = [eng, '--path', cwd,
                    '--resolution', '1920x1160', '--position', '0,0'] + extra_args
        title = 'Graphwar'
    for d in ('data', 'cache', 'config'):
        os.makedirs(os.path.join(home, d), exist_ok=True)
    # The export template only logs the selected renderer with --verbose.
    if '--verbose' not in argv:
        argv.insert(1, '--verbose')
    f = open(log_path, 'wb')
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=f, stderr=subprocess.STDOUT)
    return proc, env, title, f


def start_match_server(side, out, fixture, tcp_port, udp_port, trigger_file,
                       server_duration=300.0, log_path=None, trigger_files=None,
                       collect=None, turn_prefix=None):
    """起**脚本化对局服务器**（§T8）：`tools/match_serve.py`，把局面钉死在 fixture 那份剧本上。

    为什么必须由本脚本起（而不是另开一条命令）：本机每条 bash 命令是独立 PID namespace，
    上一条命令里 `nohup` 起的进程在下一条里就不存在（文件头 §53.7 第 2 条）；
    "起服务器 → 起游戏 → 点 → 截"必须在**同一个进程树**里完成。

    服务器自己写逐帧发送日志（`<out>/serve.jsonl`）；stdout/stderr 另存
    `<out>/serve.stderr.log`（里面也有同内容，便于 `tail` 看进度）。

    §T18：`trigger_files` 给了（多相位，`--flow endgame`）就用 `--trigger-files`；
    **不给（`--flow match`）时命令行与 T8 逐字相同**（仍是单数 `--trigger-file`）。
    """
    script = MATCH_SERVER
    if not os.path.exists(script):
        raise RuntimeError('找不到 %s' % script)
    srv_log = os.path.join(out, 'serve.jsonl')
    err_log = log_path or os.path.join(out, 'serve.stderr.log')
    cmd = [sys.executable, script,
           '--fixture', fixture,
           '--out', srv_log,
           '--side', side]
    if trigger_files:
        cmd += ['--trigger-files', ','.join(trigger_files)]
    else:
        cmd += ['--trigger-file', trigger_file]
    cmd += ['--tcp-port', str(tcp_port),
            '--udp-port', str(udp_port),
            '--duration', str(server_duration)]
    if turn_prefix is not None:
        cmd += ['--turn-prefix', str(turn_prefix)]
    if collect is not None:          # §T18：只在显式给了值时才传（match 流保持 T8 的默认 8 s）
        cmd += ['--collect', str(collect)]
    f = open(err_log, 'wb')
    proc = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT)
    return proc, srv_log, err_log, f


def wait_server_listening(srv_log, seconds=15.0):
    """等服务器把 `listening` 写进日志（= 它的 TCP 已经在听、UDP 已经在灌）。"""
    t0 = time.time()
    while time.time() - t0 < seconds:
        if os.path.exists(srv_log):
            try:
                with open(srv_log, encoding='utf-8', errors='replace') as f:
                    if '"listening"' in f.read():
                        return True
            except OSError:
                pass
        time.sleep(0.1)
    return False


# ══════════════════════════════════════════════════════════════════════════════════
# T76（2026-11-27）：**按 tick 停帧**（`--stop-plan` / `--stop-observe` 才生效）
# ══════════════════════════════════════════════════════════════════════════════════
#
# 为什么需要：`--flow replay`/`--flow match` 原本用**墙钟 wait** 决定"拍第几帧"
# （`('click', …, 2.0)` / `('wait', 45.0)`），同一份代码两次采集可给出不同读数 ——
# `docs/06-verification.md` (6-118.8) 第 1 条记的 `replay_play`/`replay_end` 名字归属互换（1126/856 vs 856/856，
# **总数 1982 px 逐位相同**）就是这么来的：差的那 270 px 是**我方回放屏多画的一根闪烁光标**
# （3×90 px 白条，见 §120.4），不是渲染差异。
#
# 本节的机制（**默认全关**，不给参数时行为与改动前逐字相同）：
#   * 目标进程里挂一个 **frida 只读探针**，每帧读该侧的**运行时 tick**：
#       - 原版 = `GraphwarTickHandler` 的 `tick` 计数器（`0x519840` 的 `rdi` + `0x40`，
#         时基/暂停标记的静态依据见 `docs/06-verification.md` (6-63)：每 tick +16_666_666 ns、`nanos==1e9` ⇔ 未暂停）；
#       - 我方 = `GwReplayDriver::progress/tick`（每帧被 `_update_replay_ui()` 调）或
#         `GraphwarPlane::set_fractional_tick(f64)`（曲线揭示每帧调，参数就是 tick 轴上的量）；
#   * 探针值到预注册目标时，**在目标进程内** `raise(SIGSTOP)` ⇒ 冻住的正是那一帧
#     （比"Python 收到消息再 kill"精确：没有 IPC 往返里多跑一帧的窗口）；
#   * 拍完 `SIGCONT` 放行，继续下一屏；
#   * `manifest.json` 记下**实际停在哪一 tick**（`frozen_value`）、探针名、目标值、冻结确认。
#
# 停帧规则本身**不在这里定**：预注册在 `fixtures/frame_capture_freeze_plan.txt`（单独 commit）。
STOP_PLAN_DEFAULT = os.path.join(FIXTURES, 'frame_capture_freeze_plan.txt')
STOP_KINDS = ('tick', 'frozen', 'ftick', 'progress', 'replay_tick', 'settle')
STOP_PROBES = ('orig_tick', 'ours_progress', 'ours_tick', 'ours_ftick', 'none')


def load_stop_plan(path):
    """读预注册停帧表 → `{(flow, screen, side): {kind, value, probe, note}}`。

    表格式（TSV，`#` 注释）：`flow  screen  side  stop_kind  stop_value  probe  note`
    `side` 可以是 `original` / `ours` / `both`（`both` = 两侧共用一条）。
    """
    plan = {}
    with open(path, encoding='utf-8') as f:
        for ln in f:
            ln = ln.rstrip('\n')
            if not ln.strip() or ln.lstrip().startswith('#'):
                continue
            cols = [c.strip() for c in ln.split('\t')]
            while len(cols) < 7:
                cols.append('')
            flow, screen, side, kind, value, probe, note = cols[:7]
            if kind not in STOP_KINDS:
                raise SystemExit('停帧表未知 stop_kind=%r（行：%r）' % (kind, ln))
            if probe and probe not in STOP_PROBES:
                raise SystemExit('停帧表未知 probe=%r（行：%r）' % (probe, ln))
            plan[(flow, screen, side)] = {'kind': kind, 'value': value,
                                          'probe': probe, 'note': note, 'line': ln}
    return plan


def stop_spec_for(plan, flow, screen, side):
    return plan.get((flow, screen, side)) or plan.get((flow, screen, 'both'))


def auto_probe(side, flow):
    """没写 probe 时的默认探针（原版 = 时基 tick；我方回放 = 驱动 tick；我方对局 = 曲线 tick）。"""
    if side == 'original':
        return 'orig_tick'
    return 'ours_tick' if flow == 'replay' else 'ours_ftick'


def freeze_agent_source():
    """frida 只读探针（T76）。**只读目标内存 + 到点数调用**，不写目标进程一个字节。

    口径：地址一律 **ELF vaddr（RVA）**，下断 = `base + RVA`（见 `AGENTS.md` 地址空间那条）。
    """
    return r"""
'use strict';
// T76 停帧探针：每帧读该侧的运行时 tick；到预注册目标时用 raise(SIGSTOP) 把进程冻在那一帧。
const ORIG_TICK_RVA = 0x519840;   // GraphwarTickHandler::tick（rdi = &handler；tick@+0x40，暂停标记@+0x28）
let probes = {};                  // name -> {last, calls, info}
let armed = false, target = null, armedProbe = null, stopped = false, stopValue = null;
let events = [];

function ev(o) { if (events.length < 300) events.push(o); try { send(o); } catch (e) {} }
function f64(buf) { try { return new Float64Array(buf)[0]; } catch (e) { return null; } }
function findSym(m, needle) {
  try { const ss = m.enumerateSymbols();
    for (let i = 0; i < ss.length; i++) if (ss[i].name.indexOf(needle) >= 0) return ss[i];
  } catch (e) {}
  return null;
}
function observe(name, v) {
  let p = probes[name];
  if (!p) { p = probes[name] = {last: null, calls: 0}; }
  p.last = v; p.calls += 1;
  if (armed && !stopped && name === armedProbe && v !== null && v >= target) {
    stopped = true; stopValue = v;
    ev({type: 'frozen', probe: name, value: v, target: target, calls: p.calls});
    try {
      const raise = new NativeFunction(Module.getGlobalExportByName('raise'), 'int', ['int']);
      raise(19);                  // SIGSTOP：进程内同步生效 —— 截的就是这一帧
    } catch (e) { ev({type: 'stop_err', msg: '' + e}); }
  }
}
function install(name) {
  if (probes[name]) return probes[name].info || {ok: true, detail: 'already'};
  let ok = false, detail = '';
  if (name === 'orig_tick') {
    const m = Process.findModuleByName('libgraphwarrust.so');
    if (m) {
      Interceptor.attach(m.base.add(ORIG_TICK_RVA), {
        onEnter() { try { observe('orig_tick', this.context.rdi.add(0x40).readU32()); } catch (e) {} },
      });
      ok = true; detail = 'libgraphwarrust.so+' + ORIG_TICK_RVA.toString(16) + ' (tick@+0x40)';
    } else { detail = 'libgraphwarrust.so 没加载（不是我方构建？）'; }
  } else if (name === 'ours_progress' || name === 'ours_tick') {
    const m = Process.findModuleByName('libgw2_rebuild.so');
    const needle = name === 'ours_progress' ? 'GwReplayDriver8progress' : 'GwReplayDriver4tick';
    const sym = m ? findSym(m, needle) : null;
    if (sym) {
      if (name === 'ours_progress') {
        Interceptor.attach(sym.address, { onLeave() { observe('ours_progress', f64(this.context.xmm0)); } });
      } else {
        Interceptor.attach(sym.address, { onLeave() { observe('ours_tick', this.context.rax.toInt32()); } });
      }
      ok = true; detail = sym.name;
    } else { detail = 'symbol *' + needle + ' 找不到'; }
  } else if (name === 'ours_ftick') {
    const m = Process.findModuleByName('libgw2_rebuild.so');
    const sym = m ? findSym(m, 'GraphwarPlane19set_fractional_tick') : null;
    if (sym) {
      Interceptor.attach(sym.address, { onEnter() { observe('ours_ftick', f64(this.context.xmm0)); } });
      ok = true; detail = sym.name;
    } else { detail = 'symbol *GraphwarPlane19set_fractional_tick 找不到'; }
  } else { detail = 'unknown probe ' + name; }
  if (!probes[name]) probes[name] = {last: null, calls: 0};
  probes[name].info = {ok: ok, detail: detail};
  ev({type: 'probe', probe: name, ok: ok, detail: detail});
  return probes[name].info;
}
rpc.exports = {
  cfg(o) {
    o = o || {};
    const names = o.probes || (o.probe ? [o.probe] : []);
    const out = {};
    for (const n of names) out[n] = install(n);
    return out;
  },
  arm(o) {
    armedProbe = (o && o.probe) || 'orig_tick';
    target = Number((o && o.target) || 0);
    armed = true; stopped = false; stopValue = null;
    return {probe: armedProbe, target: target};
  },
  disarm() { armed = false; return true; },
  state() {
    const p = {};
    for (const k in probes) p[k] = {last: probes[k].last, calls: probes[k].calls, info: probes[k].info || null};
    return {probes: p, armed: armed, target: target, armed_probe: armedProbe,
            stopped: stopped, stop_value: stopValue, events: events.slice(-40)};
  },
};
"""


def _proc_state(pid):
    """`/proc/<pid>/stat` 的状态字母（`T` = 被 SIGSTOP 冻住；`R`/`S` = 在跑）。"""
    try:
        with open('/proc/%d/stat' % pid) as f:
            return f.read().rsplit(')', 1)[1].split()[0]
    except (OSError, IndexError):
        return ''


def _wait_proc_state(pid, wanted, seconds):
    t0 = time.time()
    while time.time() - t0 < seconds:
        if _proc_state(pid) in wanted:
            return True
        time.sleep(0.01)
    return False


def _probe_series(freezer, probe, n=4, gap=0.1):
    """标定用：连续读 n 次探针值（判断"这个探针到底有没有在动"）。"""
    out = []
    for _ in range(n):
        try:
            st = freezer.state()
            p = (st.get('probes') or {}).get(probe) or {}
            out.append(p.get('last'))
        except Exception:  # noqa: BLE001
            out.append(None)
        time.sleep(gap)
    return out


class StopFreezer:
    """按 tick 停帧的代理（T76）：装探针 → 到点冻住 → 拍 → 放行。

    冻结有两种来源，两者都会在 `record` 里标清：
    * `tick` / `ftick` / `progress` / `replay_tick` —— 目标进程内 `raise(SIGSTOP)`（**在那一帧内**）；
    * `frozen` —— 探针值连续 N 次采样不变（= 时钟已停，例如回放载入即暂停）⇒ 本侧发 SIGSTOP；
    * `settle` —— 该侧这一屏**没有可读的运行时 tick**（我方对局屏的动画走墙钟，见 §120.6），
      只能墙钟等：登记为**推断**，并在 manifest 里把 `frozen_value` 留空。
    """

    def __init__(self, pid, side, log_path=None):
        import frida                                    # 只有启用停帧才需要 frida
        self.pid = pid
        self.side = side
        self.dev = frida.get_local_device()
        self.session = self.dev.attach(pid)
        self.script = self.session.create_script(freeze_agent_source(), runtime='v8')
        self.msgs = []
        self.log_path = log_path
        self.fout = open(log_path, 'w', encoding='utf-8') if log_path else None
        self.script.on('message', self._on_message)
        self.script.load()

    def _on_message(self, msg, _data):
        if msg.get('type') == 'error':
            rec = {'type': 'js_error', 'msg': msg.get('description')}
        else:
            rec = msg.get('payload') or {}
        self.msgs.append(rec)
        if self.fout is not None:
            self.fout.write(json.dumps(rec, ensure_ascii=False) + '\n')
            self.fout.flush()

    def configure(self, probes):
        return self.script.exports_sync.cfg({'probes': list(probes)})

    def arm(self, probe, target):
        return self.script.exports_sync.arm({'probe': probe, 'target': target})

    def state(self):
        return self.script.exports_sync.state()

    def disarm(self):
        try:
            return self.script.exports_sync.disarm()
        except Exception:  # noqa: BLE001
            return None

    def begin(self, spec, side, flow, timeout=60.0, snap_probe=None):
        """按预注册规则把这一屏停住；返回 `record`（拍完调 `end` 收尾）。

        `snap_probe`（可选，只有 `settle` 用）= 一个"现在截一帧并回 sha256"的函数：
        停帧前先过一道**内容稳定闸**（相邻两帧逐字节相同才停），因为墙钟偏移猜不准
        "我方这一屏什么时候才算过渡完"（实测跨轮 5.7 s 已稳 / 6.0 s 还没稳）。
        """
        kind = spec['kind']
        probe = spec['probe'] or auto_probe(side, flow)
        rec = {'stop_kind': kind, 'stop_value_requested': spec['value'],
               'stop_probe': probe if probe != 'none' else None, 'stop_line': spec['line']}
        if kind == 'settle':
            # 这一屏该侧没有可读的运行时 tick（我方对局屏动画走墙钟）⇒ 先按墙钟等到
            # `stop_value` 秒，再过一个**内容稳定闸**：连拍（0.6 s 间隔）直到相邻两帧
            # **逐字节相同**才停 —— 墙钟秒数只是"最早可以开始等"的下界，真正的停帧判据是
            # "画面不再变"这件事本身（不是猜秒数）。停住之后 3 帧自然逐字节相同。
            time.sleep(float(spec['value']))
            if snap_probe is not None:
                hist = []
                prev = snap_probe()
                deadline = time.time() + timeout
                while time.time() < deadline:
                    time.sleep(0.6)
                    cur = snap_probe()
                    hist.append({'prev': prev[:12], 'cur': cur[:12],
                                 't_rel': round(time.time(), 3), 'same': cur == prev})
                    if cur == prev:
                        break
                    prev = cur
                else:
                    raise RuntimeError('内容稳定闸超时：%.0fs 内没出现相邻两帧逐字节相同（%s）'
                                       % (timeout, hist[-3:]))
                rec['stop_stable_probes'] = hist[-4:]
            os.kill(self.pid, signal.SIGSTOP)
            rec['stop_frozen'] = _wait_proc_state(self.pid, ('T',), 5.0)
            rec['stop_inferred'] = True                # 没有运行时 tick 读数 ⇒ 推断
            return rec
        info = self.configure([probe])
        rec['stop_probe_info'] = info.get(probe)
        if not (rec['stop_probe_info'] or {}).get('ok'):
            raise RuntimeError('停帧探针装不上：%s（%s）' % (probe, rec['stop_probe_info']))
        if kind == 'frozen':
            n = int(float(spec['value']))
            hist, t0, got = [], time.time(), None
            while time.time() - t0 < timeout:
                st = self.state()
                p = (st.get('probes') or {}).get(probe) or {}
                if p.get('calls'):
                    hist.append(p.get('last'))
                    if len(hist) > n and all(v == hist[-1] for v in hist[-(n + 1):]):
                        got = hist[-1]
                        break
                time.sleep(0.12)
            if got is None:
                raise RuntimeError('停帧失败：%s 的值在 %.0fs 内没连续 %d 次采样不变'
                                   '（最近采样：%s）' % (probe, timeout, n, hist[-12:]))
            rec['stop_value_inferred'] = got
            os.kill(self.pid, signal.SIGSTOP)          # 时钟已停，这里只是把 3 帧钉成逐字节相同
            rec['stop_frozen'] = _wait_proc_state(self.pid, ('T',), 5.0)
            return rec
        # tick / ftick / progress / replay_tick：进程内 raise(SIGSTOP)
        # 目标值支持 `+K` = **相对 arming 时刻的读数**（跨轮 boot 时间会飘，绝对值钉不住同一视觉状态；
        # 相对值钉的是"从同一个协议点起再走 K 个 tick"，才是可复现的那条口径）
        raw = str(spec['value'])
        if raw.startswith('+'):
            st = self.state()
            cur = ((st.get('probes') or {}).get(probe) or {}).get('last')
            if cur is None:
                self.disarm()
                raise RuntimeError('停帧失败：相对目标 %r 需要探针先有读数（%s 一次都没调到）'
                                   '—— 这一屏没有该探针时停帧表应写 settle' % (raw, probe))
            target = float(cur) + float(raw[1:])
            rec['stop_target_basis'] = cur
        else:
            target = float(raw)
        rec['stop_value_target'] = target
        self.arm(probe, target)
        ok = _wait_proc_state(self.pid, ('T',), timeout)
        rec['stop_frozen'] = ok
        if not ok:
            self.disarm()
            raise RuntimeError('停帧失败：%s 在 %.0fs 内没到 %s（进程没被冻住）' %
                               (probe, timeout, spec['value']))
        return rec

    def end(self, rec, settle_after=0.35):
        """拍完：SIGCONT 放行 → 再读冻结值 → 解除武装 → 写回实际 tick。

        ⚠️ 顺序是硬的：**进程冻在 SIGSTOP 上时 frida RPC 一律不通**（目标进程所有线程都停了），
        所以必须先 SIGCONT、等等它真的跑起来，才能问冻结值 —— 反着写会**永远挂住**
        （2026-11-27 实测踩过，第一次跑就这么卡的）。
        """
        if rec.get('stop_frozen'):
            os.kill(self.pid, signal.SIGCONT)
            _wait_proc_state(self.pid, ('R', 'S', 'D'), 10.0)
            time.sleep(0.15)                            # 让被冻住的那条 frida 钩子先返回
        st = None
        for _ in range(20):
            try:
                st = self.state()
                break
            except Exception as e:  # noqa: BLE001
                st = {'err': str(e)}
                time.sleep(0.1)
        self.disarm()
        probes = (st or {}).get('probes') or {}
        probe = rec.get('stop_probe')
        p = probes.get(probe) or {}
        rec['stop_value_observed'] = p.get('last')       # 放行后读到的**探针当前值**
        rec['stop_value_frozen'] = (st or {}).get('stop_value') or rec.get('stop_value_inferred')
        rec['stop_probe_calls'] = p.get('calls')
        rec['stop_events'] = [e for e in ((st or {}).get('events') or []) if 'frozen' in str(e.get('type'))]
        rec['stop_resumed_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
        time.sleep(settle_after)
        return rec

    def close(self):
        try:
            self.session.detach()
        except Exception:  # noqa: BLE001
            pass
        if self.fout is not None:
            try:
                self.fout.close()
            except Exception:  # noqa: BLE001
                pass


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--side', choices=['original', 'ours'], required=True)
    ap.add_argument('--out', required=True, help='产物目录（PNG + manifest.json + 日志）')
    ap.add_argument('--display-num', type=int, default=81)
    ap.add_argument('--settle-boot', type=float, default=4.0,
                    help='窗口出现到第一次截图之间等多久（默认 4 s，写死在预注册 §2）')
    ap.add_argument('--home', default=None, help='HOME（默认 <out>/home）')
    ap.add_argument('--game-arg', action='append', default=[], help='透传给游戏的额外参数')
    ap.add_argument('--shots', default=None, help='截图输出子目录（默认 <out>/frames）')
    ap.add_argument('--flow', default='replay',
                    choices=['campaign', 'replay', 'static', 'match', 'endgame',
                             'lobby', 'player', 'player-edit', 'setup', 'connect', 'matchpop', 'level'],
                    help='点法：replay = 增补 1 的四屏（回放局面，默认）；campaign = 原登记的三屏；'
                         'static = T6 的静态两屏（campaign / level_popup，见 fixtures/static_screens_targets.txt）；'
                         'match = T8 的对局屏两屏（match_ready / match_play，见 fixtures/frame_match_events.txt）；'
                         'endgame = T18 的三屏（match_ready / match_play / endgame_popup，'
                         '见 fixtures/frame_endgame_events.txt）；'
                         'player-edit = 点选三件商品再返回玩家页；lobby/player/setup/connect/matchpop/level = T20 的剩余 13 屏'
                         '（见 fixtures/frame_rest_targets.txt §1）')
    # ── T8（`--flow match` 专用；不给 ⇒ 行为与既有三支完全一致）────────────────────────
    ap.add_argument('--match-fixture', default=None,
                    help='对局屏的事件序列 fixture（默认按 flow 取：match ⇒ fixtures/frame_match_events.txt，'
                         'endgame ⇒ fixtures/frame_endgame_events.txt）')
    ap.add_argument('--endgame-wait', type=float, default=None,
                    help='T18：phase3 发出后到拍 endgame_popup 之间等多久（默认 ENDGAME_WAIT 常量）')
    ap.add_argument('--turn-prefix', type=int, choices=TURN_PREFIXES,
                    help='仅 endgame，第三阶段前 N 条合并发送，停 0.85 秒再按原间隔发余下事件')
    ap.add_argument('--match-collect', type=float, default=None,
                    help='T18：服务器发完最后一相位后把连接留多久（秒）。不给 ⇒ match 流用服务器默认 8；'
                         'endgame 流默认 ENDGAME_SERVER_COLLECT（120）—— 否则拍到的是断线弹窗')
    ap.add_argument('--match-tcp-port', type=int, default=46702,
                    help='脚本化服务器的 TCP 端口（必须与 fixture [meta] tcp_port 一致，'
                         '否则 LAN 广播里的 address 指向错的地方）')
    ap.add_argument('--match-udp-port', type=int, default=42968,
                    help='LAN 发现端口（原版 LAN 大厅绑 42968，观测值）')
    ap.add_argument('--match-server-duration', type=float, default=300.0,
                    help='服务器进程活多久（秒）；采集全程通常 < 120 s')
    ap.add_argument('--client', help='复原端工作目录（仅 --side ours --ours-mode project）')
    ap.add_argument('--seed-replays', action='store_true',
                    help='复制所选冻结回放到独立存档（不写快照）')
    ap.add_argument('--obstacle-replay', action='store_true',
                    help='用 --flow replay --seed-replays 实播 1783413739，检查两处弹坑（需 Pillow）')
    # ── T2（消引擎版本混淆项）新增：都不给 ⇒ 行为与 94 号那一轮完全一致 ──────────────
    ap.add_argument('--engine', default=None,
                    help='「我方」侧引擎二进制（默认 <ws>/tools/Godot_v4.7.2-stable_linux.x86_64）')
    ap.add_argument('--game-dir', default=None,
                    help='原版游戏目录（内有 Graphwar.x86_64 + Graphwar.pck；默认自动探测）')
    ap.add_argument('--snapshot', default=None, help='冻结回放快照目录（默认自动探测）')
    ap.add_argument('--ours-mode', choices=['project', 'pck'], default='project',
                    help='我方侧部署形态：project = `godot --path client`（需要编辑器版引擎）；'
                         'pck = 导出模板 + 同名 .pck（4.7.0 release export template 只认这种）')
    ap.add_argument('--ours-pck-dir', default=None,
                    help='--ours-mode pck 时：放 <引擎同名词>.pck 与 libgw2_rebuild.so 的目录')
    # ── T76（按 tick 停帧；**不给这两个参数时行为与改动前逐字相同**）──────────────────
    ap.add_argument('--stop-plan', nargs='?', const=STOP_PLAN_DEFAULT, default=None,
                    help='预注册停帧表（默认 %s）：按该侧的**运行时 tick** 决定停在哪一帧，'
                         '而不是墙钟 wait。给 `-` 时用 --freeze-tick 的单值（见下）。'
                         % os.path.basename(STOP_PLAN_DEFAULT))
    ap.add_argument('--freeze-tick', type=float, default=None,
                    help='T76 单值覆盖：所有**计划里列出的屏**都停在这个 tick 上（调试用）')
    ap.add_argument('--stop-observe', action='store_true',
                    help='T76 标定模式：只装探针、每屏记录 tick 读数（**不冻结**），用来定预注册值')
    ap.add_argument('--stop-probe', default=None, choices=list(STOP_PROBES),
                    help='T76 --stop-observe 用哪个探针（默认按 side/flow 自动）')
    ap.add_argument('--stop-timeout', type=float, default=60.0,
                    help='T76 等"探针到目标/值稳定"的上限秒数（默认 60）')
    args = ap.parse_args(argv)
    if args.turn_prefix is not None and args.flow != 'endgame':
        ap.error('--turn-prefix 仅适用于 --flow endgame')
    if args.client and (args.side != 'ours' or args.ours_mode != 'project'):
        ap.error('--client 仅用于复原端的 project 模式')
    client = os.path.abspath(args.client or CLIENT)
    if args.obstacle_replay and (args.flow != 'replay' or not args.seed_replays or
                                 args.stop_plan or args.stop_observe):
        ap.error('--obstacle-replay 需要 --flow replay --seed-replays，不能和停帧模式合用')

    out = os.path.abspath(args.out)
    frames_dir = os.path.abspath(args.shots or os.path.join(out, 'frames'))
    home = os.path.abspath(args.home or os.path.join(out, 'home'))
    for d in (out, frames_dir, home):
        os.makedirs(d, exist_ok=True)

    engine_bin = os.path.abspath(args.engine or GODOT) if args.side == 'ours' else None
    started = time.monotonic()
    manifest = {'side': args.side, 'flow': args.flow,
                'frame_clock': 'monotonic', 'settle_boot_s': args.settle_boot,
                'display': ':%d' % args.display_num,
                'out': out, 'frames_dir': frames_dir, 'home': home,
                'started_at': time.strftime('%Y-%m-%dT%H:%M:%S'),
                'frames_per_screen': FRAMES_PER_SCREEN, 'frame_gap_s': FRAME_GAP_S,
                'steps': [], 'frames': [], 'notes': [],
                # 引擎身份（**T2 的对照量**：原版 4.7.0 / 我方 4.7.2 的混淆项就消在这一行）
                'ours_mode': args.ours_mode, 'game_args': args.game_arg,
                'engine': engine_bin,
                'engine_version': engine_version(engine_bin) if engine_bin else
                                  engine_version(os.path.join(os.path.abspath(args.game_dir or GAME_DIR),
                                                              'Graphwar.x86_64')),
                'game_dir': os.path.abspath(args.game_dir or GAME_DIR),
                # 2026-11-26：**把"测的是哪棵树"写进 manifest** —— 工作树里跑时原来的
                # `_find_repo()` 会走到主 checkout（见 `_find_repo` 的 docstring），
                # 拍出来的是旧客户端却不报错；现在事后可以只查这一行。
                'repo': REPO, 'client': client, 'external': _EXT}

    # ⚠️ 2026-11-26 加：`--flow replay` 不播种回放时，两侧都会停在空的回放列表/黑画面，
    # 跨侧对拍会得到 **假 0 px**（实测亮像素占比 0.0% vs 播种后 55.6%）。
    # 这条闸是为了让"忘记播种"变成显式失败，而不是静默变成一个漂亮数字。
    if args.flow == 'replay' and not args.seed_replays:
        ap.error('--flow replay 必须同时给 --seed-replays：否则两侧都拍成空回放列表，'
                 'frame_diff 会得到假 0 px（见 AGENTS.md 采集坑、docs/06-verification.md (6-101)）')

    if args.seed_replays:
        names = SNAPSHOT_REPLAYS
        if args.obstacle_replay:
            names = [OBSTACLE_REPLAY]
            manifest['obstacle_replay_sha256'] = OBSTACLE_SHA256
        expected = frozen_digests(names)
        if args.obstacle_replay and expected[OBSTACLE_REPLAY] != OBSTACLE_SHA256:
            ap.error('障碍回放与冻结快照不符')
        try:
            manifest['replays_seeded'] = seed_replays(
                args.side, home, args.snapshot, names, expected=expected)
        except (OSError, ValueError) as error:
            ap.error(str(error))
        manifest['replay_sha256'] = expected
        log('回放已就位: %s' % manifest['replays_seeded'])

    # ── T76：预注册停帧表（不给 --stop-plan/--stop-observe ⇒ 下面全不生效）───────────────
    stop_plan = None
    if args.stop_plan and args.stop_plan != '-':
        path = os.path.abspath(args.stop_plan)
        if not os.path.exists(path):
            raise SystemExit('找不到预注册停帧表: %s' % path)
        stop_plan = load_stop_plan(path)
        with open(path, 'rb') as f:
            manifest['stop_plan'] = {'path': path, 'sha256': hashlib.sha256(f.read()).hexdigest(),
                                     'lines': len(stop_plan), 'freeze_tick': args.freeze_tick}
        log('停帧表: %s（%d 条规则）' % (os.path.basename(path), len(stop_plan)))
    elif args.stop_plan == '-':
        if args.freeze_tick is None:
            ap.error('--stop-plan - 需要同时给 --freeze-tick')
        stop_plan = {}
        manifest['stop_plan'] = {'path': None, 'sha256': None, 'freeze_tick': args.freeze_tick}

    # ── T8：`--flow match` 要一台脚本化服务器把局面钉死（只在这条分支上做，既有三支不受影响）──
    # ── T8 / T18 / T20：脚本化服务器（`match` / `endgame` / 大厅·设置·连接·对局弹窗各支）──
    match_srv = None
    match_srv_files = None
    trigger_file = os.path.join(out, 'phase2.trigger')
    trigger_files = []
    needs_server = args.flow in MATCH_FLOWS
    if needs_server:
        # §T20：新增 flow 可能连着跑（同一个 TCP 端口）⇒ 先等上一条把端口放掉。
        # `match` / `endgame` 两位的行为一位不改（不放这个等待进去）。
        if args.flow not in ('match', 'endgame') and not wait_tcp_port_free(args.match_tcp_port):
            raise SystemExit('TCP %d 一直被人占着（上一条 flow 的服务器没收干净）'
                             % args.match_tcp_port)
        default_fixture = ('frame_endgame_events.txt' if args.flow == 'endgame'
                           else 'frame_match_events.txt')
        fixture = os.path.abspath(args.match_fixture or os.path.join(FIXTURES, default_fixture))
        if not os.path.exists(fixture):
            raise SystemExit('找不到对局屏 fixture: %s' % fixture)
        # 有几个相位 ⇒ 有几个触发文件（相位 2..N 各一个；名字与 T8 的 phase2.trigger 同一套）
        if args.turn_prefix is not None and file_digest(fixture) != ENDGAME_SHA:
            ap.error('--turn-prefix 只适用于原有三阶段结算剧本')
        n_phases = count_phases(fixture)
        trigger_files = [os.path.join(out, 'phase%d.trigger' % (i + 2))
                         for i in range(n_phases - 1)]
        # 上一轮留下的触发文件必须删掉，否则服务器会以为"已经可以发下一相位了"
        for tf in trigger_files:
            if os.path.exists(tf):
                os.remove(tf)
        # 单相位/无相位（不该发生）时不传任何触发；两相位时**仍走 T8 的单数参数**，命令行逐字不变
        multi = trigger_files if len(trigger_files) > 1 else None
        collect = args.match_collect
        if collect is None and args.flow == 'endgame':
            collect = ENDGAME_SERVER_COLLECT     # 只在 endgame 流上兜底（match 流仍不传 = T8 的 8 s）
        match_srv, srv_log, err_log, srv_handle = start_match_server(
            args.side, out, fixture, args.match_tcp_port, args.match_udp_port, trigger_file,
            server_duration=args.match_server_duration, trigger_files=multi, collect=collect,
            turn_prefix=args.turn_prefix)
        match_srv_files = (srv_log, err_log, srv_handle)
        attempt = 0
        while not wait_server_listening(srv_log) and attempt < 3:
            # 起不来就**当场收掉**再重试（否则它会一直占着 46702，下一条 flow 起不来 —— 本轮实测踩过）。
            # T20 新增的 flow 连着跑时，上一条的服务器端口释放与本条的 bind 之间会有很短的窗口
            # ⇒ `OSError: [Errno 98] Address already in use`。既有 `--flow match` 不重试。
            kill_proc(match_srv, '脚本化服务器')
            if args.flow == 'match':
                break
            attempt += 1
            log('脚本化服务器起不来，%.1f s 后重试（第 %d 次）' % (5.0 * attempt, attempt))
            time.sleep(5.0 * attempt)
            if not wait_tcp_port_free(args.match_tcp_port):
                continue
            match_srv, srv_log, err_log, srv_handle = start_match_server(
                args.side, out, fixture, args.match_tcp_port, args.match_udp_port, trigger_file,
                server_duration=args.match_server_duration)
            match_srv_files = (srv_log, err_log, srv_handle)
        if not wait_server_listening(srv_log):
            kill_proc(match_srv, '脚本化服务器')
            raise SystemExit('脚本化服务器起不来（见 %s）' % err_log)
        log('脚本化服务器就绪：tcp=%d udp=%d fixture=%s（%d 个相位，%d 个触发文件）' %
            (args.match_tcp_port, args.match_udp_port, os.path.basename(fixture),
             n_phases, len(trigger_files)))
        manifest['match'] = {'fixture': fixture, 'fixture_sha256': file_digest(fixture),
                             'server_log': srv_log,
                             'server_stderr': err_log, 'trigger_file': trigger_file,
                             'tcp_port': args.match_tcp_port, 'udp_port': args.match_udp_port}
        if args.turn_prefix is not None:
            manifest['match']['turn_prefix'] = args.turn_prefix
        if len(trigger_files) > 1:            # T18：多相位多出来的字段（match 那份 manifest 不变）
            manifest['match']['trigger_files'] = trigger_files
            manifest['match']['phases'] = n_phases

    # ── T20：`--flow connect` 需要一条"只 accept、不发字节"的 TCP 监听（预注册 §2.3）──
    silent_srv = None
    silent_files = None
    if args.flow == 'connect':
        silent_srv, silent_files = start_silent_listener(CONNECT_SILENT_PORT, out)
        if not wait_listening(silent_files[0]):
            kill_proc(silent_srv, '静默 TCP 监听')
            raise SystemExit('静默 TCP 监听起不来（见 %s）' % silent_files[0])
        log('静默 TCP 监听就绪：127.0.0.1:%d（只收不发）' % CONNECT_SILENT_PORT)
        manifest['silent_listener'] = {'port': CONNECT_SILENT_PORT, 'log': silent_files[0]}

    xvfb = game = freezer = None
    xlog = flog = None
    ok = False
    try:
        xvfb, display, env, xlog = start_xvfb(args.display_num, os.path.join(out, 'xvfb.log'))
        if not wait_display(display, env) or xvfb.poll() is not None:
            raise RuntimeError('Xvfb %s 起不来（见 xvfb.log）' % display)
        log('Xvfb %s 就绪' % display)

        game, genv, title, flog = start_game(args.side, display, home,
                                             os.path.join(out, 'game.log'), args.game_arg,
                                             engine=args.engine, game_dir=args.game_dir,
                                             ours_mode=args.ours_mode,
                                             ours_pck_dir=args.ours_pck_dir, client=client)
        win = wait_window(display, genv, title)
        if not win:
            raise RuntimeError('等不到游戏窗口（见 game.log）')
        geo = window_geometry(win, genv)
        manifest['window'] = {'id': win, 'geometry': geo, 'title_pattern': title}
        log('窗口 %s 几何 %sx%s+%s+%s' % (win, geo.get('WIDTH'), geo.get('HEIGHT'),
                                          geo.get('X'), geo.get('Y')))
        time.sleep(args.settle_boot)

        # ── T76：停帧代理（`--stop-plan` / `--stop-observe` 才建；否则一行都不跑）────────
        freezer = None
        if stop_plan is not None or args.stop_observe:
            try:
                freezer = StopFreezer(game.pid, args.side,
                                      os.path.join(out, 'stop_agent.jsonl'))
                log('停帧代理已挂上 pid=%d（frida）' % game.pid)
                manifest['stop_agent'] = {'pid': game.pid,
                                          'log': os.path.join(out, 'stop_agent.jsonl'),
                                          'observe': bool(args.stop_observe)}
                # 探针必须**在进屏之前**装好：原版回放屏"载入即暂停" ⇒ 进屏之后 tick 钩子
                # 一次都不会再被调到（实测：进屏后才装 ⇒ calls 恒 0，等不到"值不变"）。
                want = []
                if stop_plan:
                    for (fl, sc, sd), spec in stop_plan.items():
                        if fl == args.flow and sd in (args.side, 'both'):
                            pr = spec['probe'] or auto_probe(args.side, args.flow)
                            if pr and pr != 'none' and pr not in want:
                                want.append(pr)
                if args.stop_observe:
                    pr = args.stop_probe or auto_probe(args.side, args.flow)
                    if pr and pr != 'none' and pr not in want:
                        want.append(pr)
                if want:
                    info = freezer.configure(want)
                    manifest['stop_agent']['probes'] = info
                    log('停帧探针预装：%s' % {k: (v or {}).get('ok') for k, v in info.items()})
            except Exception as e:  # noqa: BLE001
                raise RuntimeError('停帧代理挂不上（frida attach 失败）：%s' % e)
        if freezer is not None:
            manifest.setdefault('stops', [])

        for screen, steps in steps_for(args.flow, args.side, args.endgame_wait, args.obstacle_replay):
            for st in steps:
                if st[0] == 'click':
                    click(genv, st[1], st[2])
                    manifest['steps'].append({'screen': screen, 'action': 'click',
                                              'xy': list(st[1]), 'settle_s': st[2]})
                elif st[0] == 'wait':
                    time.sleep(st[1])
                    manifest['steps'].append({'screen': screen, 'action': 'wait',
                                              'seconds': st[1]})
                    log('%s: wait %.1fs' % (screen, st[1]))
                elif st[0] == 'hold':
                    hold(genv, st[1], st[2], st[3])
                    manifest['steps'].append({'screen': screen, 'action': 'hold',
                                              'xy': list(st[1]), 'hold_s': st[2],
                                              'settle_s': st[3]})
                elif st[0] == 'trigger':
                    # §T8：`--flow match` 专用 —— 拍完 S7 之后 touch 触发文件，
                    # 服务器看到它就发 phase2（比 sleep 稳：不会与截图抢时间）
                    # §T18：步里可以带序号（`('trigger', 1)` = 第 2 个触发文件 = phase3）；
                    # 不带/`None` ⇒ 0 ⇒ 仍是 `phase2.trigger` 那一个，T8 行为不变。
                    ti = st[1] if len(st) > 1 and st[1] is not None else 0
                    tf_path = trigger_files[ti] if ti < len(trigger_files) else trigger_file
                    with open(tf_path, 'w') as tf:
                        tf.write('%s %s\n' % (screen, time.strftime('%Y-%m-%dT%H:%M:%S')))
                    manifest['steps'].append({'screen': screen, 'action': 'trigger',
                                              'file': tf_path})
                elif st[0] == 'type':
                    # §T20：`--flow connect` 往 JoinIpPopUp 的输入框里打字
                    # （`--delay 120` 与既有工具的口径一致；打太快 Godot 会丢字符）
                    xdo(genv, 'type', '--delay', '120', st[1])
                    time.sleep(0.4)
                    manifest['steps'].append({'screen': screen, 'action': 'type',
                                              'text': st[1]})
                elif st[0] == 'key':
                    # §T20：`key ctrl+a` = 清空输入框（原版**不会**自己清）
                    xdo(genv, 'key', st[1])
                    time.sleep(0.3)
                    manifest['steps'].append({'screen': screen, 'action': 'key',
                                              'key': st[1]})
                log('%s: %s' % (screen, st[0]))
            # ── T76：拍之前把这一屏**停到预注册的那一 tick**（不给停帧参数 ⇒ 什么都不做）──
            stop_rec = None
            if freezer is not None:
                if args.stop_observe:
                    probe = args.stop_probe or auto_probe(args.side, args.flow)
                    info = freezer.configure([probe])
                    time.sleep(0.5)                      # 让探针跑几帧再读
                    stt = freezer.state()
                    p = (stt.get('probes') or {}).get(probe) or {}
                    stop_rec = {'stop_kind': 'observe', 'stop_probe': probe,
                                'stop_probe_info': info.get(probe),
                                'stop_value_observed': p.get('last'),
                                'stop_probe_calls': p.get('calls'),
                                'stop_observe_series': _probe_series(freezer, probe, 4, 0.1)}
                    log('%s: observe %s -> %s（calls=%s）' % (
                        screen, probe, stop_rec['stop_value_observed'],
                        stop_rec['stop_probe_calls']))
                else:
                    spec = stop_spec_for(stop_plan, args.flow, screen, args.side)
                    if spec is None:
                        stop_rec = {'stop_kind': 'none'}
                        log('%s: 停帧表里没有这一屏，按默认拍' % screen)
                    else:
                        if args.freeze_tick is not None:
                            spec = dict(spec, kind='tick', value=str(args.freeze_tick))
                        log('%s: 停帧 %s=%s（%s）' % (screen, spec['kind'], spec['value'],
                                                     spec['probe'] or 'auto'))
                        _probe_path = os.path.join(frames_dir, '_stable_probe.png')

                        def _snap_probe():
                            return snap(genv, win, _probe_path)['sha256']

                        stop_rec = freezer.begin(spec, args.side, args.flow,
                                                 timeout=args.stop_timeout,
                                                 snap_probe=_snap_probe)
                        log('%s: 已冻住（SIGSTOP）→ 拍 3 帧' % screen)
            for i in range(FRAMES_PER_SCREEN):
                path = os.path.join(frames_dir, '%s_%d.png' % (screen, i + 1))
                rec = snap(genv, win, path)
                rec.update({'screen': screen, 'index': i + 1,
                            't_rel_s': round(time.monotonic() - started, 6)})
                manifest['frames'].append(rec)
                log('%s #%d -> %s' % (screen, i + 1, rec['file']))
                if i + 1 < FRAMES_PER_SCREEN:
                    time.sleep(FRAME_GAP_S)
            if stop_rec is not None:
                if freezer is not None and stop_rec.get('stop_frozen') is not None and \
                        not args.stop_observe:
                    stop_rec = freezer.end(stop_rec)
                manifest['stops'].append(dict(stop_rec, screen=screen))
        if args.obstacle_replay:
            manifest['obstacle_samples'] = obstacle_samples(frames_dir)
            log('弹坑采样 ' + json.dumps(manifest['obstacle_samples']))
        ok = True
    except Exception as e:  # noqa: BLE001
        manifest['error'] = str(e)
        log('失败：%s' % e)
    finally:
        # T76：进程可能还冻在 SIGSTOP 上（异常路径）⇒ 先放行，否则 SIGTERM 会一直挂着
        if game is not None and _proc_state(game.pid) == 'T':
            try:
                os.kill(game.pid, signal.SIGCONT)
            except OSError:
                pass
        if freezer is not None:
            freezer.close()
        for p in (game, xvfb):
            if p is not None and p.poll() is None:
                try:
                    p.send_signal(signal.SIGTERM)
                    p.wait(timeout=10)
                except Exception:  # noqa: BLE001
                    try:
                        p.kill()
                    except Exception:  # noqa: BLE001
                        pass
        for f in (flog, xlog):
            if f is not None:
                try:
                    f.close()
                except Exception:  # noqa: BLE001
                    pass
        # §T8：脚本化服务器收摊（它自己会把 summary 写进 serve.jsonl）
        if match_srv is not None:
            try:
                if match_srv.poll() is None:
                    match_srv.send_signal(signal.SIGTERM)
                    try:
                        match_srv.wait(timeout=10)
                    except Exception:  # noqa: BLE001
                        match_srv.kill()
            except Exception as e:  # noqa: BLE001
                log('收服务器失败：%s' % e)
        if match_srv_files is not None:
            try:
                match_srv_files[2].close()
            except Exception:  # noqa: BLE001
                pass
            manifest.setdefault('match', {})['server_rc'] = (
                match_srv.returncode if match_srv is not None else None)
        # §T20：静默 TCP 监听收摊（`--flow connect` 专用；不收拾会占着 46799 让下一轮起不来）
        if silent_srv is not None:
            try:
                if silent_srv.poll() is None:
                    silent_srv.send_signal(signal.SIGTERM)
                    try:
                        silent_srv.wait(timeout=10)
                    except Exception:  # noqa: BLE001
                        silent_srv.kill()
            except Exception as e:  # noqa: BLE001
                log('收静默监听失败：%s' % e)
        if silent_files is not None:
            try:
                silent_files[1].close()
            except Exception:  # noqa: BLE001
                pass
            manifest.setdefault('silent_listener', {})['rc'] = (
                silent_srv.returncode if silent_srv is not None else None)
        game_log = os.path.join(out, 'game.log')
        if game is not None and os.path.isfile(game_log):
            with open(game_log, encoding='utf-8', errors='replace') as stream:
                lines = stream.readlines()
            manifest['renderer'] = next((line.strip() for line in lines if ' - Using Device' in line), None)
            manifest['msaa_2d_unsupported'] = any('2D MSAA is not yet supported' in line for line in lines)
        manifest['ok'] = ok
        manifest['finished_at'] = time.strftime('%Y-%m-%dT%H:%M:%S')
        with open(os.path.join(out, 'manifest.json'), 'w') as f:
            json.dump(manifest, f, ensure_ascii=False, indent=1)
        log('manifest -> %s (ok=%s)' % (os.path.join(out, 'manifest.json'), ok))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
