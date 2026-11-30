# 08 · 坐标系（graphwar_plane.rs）

状态：**核心变换（§4）与命中判定（§6）已解出**；y 轴方向与掩膜填充时机仍属未知。

## 1. 模块的函数清单（修正后）

函数边界以 Ghidra 为准（见 `02-module-map.md` §12），换算 `REA 地址 = 虚地址 + 0x100000`。

| 虚地址 | REA 地址 | 规模 | 特征 | 身份 |
|---|---|---|---|---|
| `0x4b2260` | `0x5b2260` | 85 行 | 5 个调用 | **`ImplementsGodotApi::__register_methods`**（注册胶水）|
| `0x4b23e0` | `0x5b23e0` | 79 行 | 5 个调用 | **`ImplementsGodotApi::__register_constants`**（注册胶水）|
| `0x4b5df0` | `0x5b5df0` | **960 行** | 53 个调用，含 `30.0` / `50.0` | **`GraphwarPlane::draw`**（`src/graphwar_plane.rs:84`，9 个双向唯一锚）|
| `0x4b7a70` | `0x5b7a70` | 261 行 | 27 个调用 | **`GraphwarPlane::ready`**（`:218`，4 个锚）|
| `0x4b83f0` | `0x5b83f0` | 164 行 | 18 个调用 | **`GraphwarPlane::process`**（`:254`，2 个锚）|
| `0x4bc490` | `0x5bc490` | 145 行 | 10 个调用 | 属 `graphwar_plane.rs`（Location `:33:10`）；**方法名未定** |
| `0x4bc6b0` | `0x5bc6b0` | 86 行 | 8 个调用 | **`_::__init::__inner_init`（a）**（注册胶水）|
| `0x4bc860` | `0x5bc860` | 152 行 | 9 个调用 | 属 `graphwar_plane.rs`（Location `:179:1`）；**方法名未定** |
| `0x4bcab0` | `0x5bcab0` | 85 行 | 7 个调用 | **`_::__init::__inner_init`（b）** + `_INIT_9`：Rust lazy static 初始化 |
| `0x4be3e0` | — | — | — | Ghidra 未产出（外部/无体）；`GraphwarPlane::obstacle_partial_update_event`（`:174`）|

> **七行"待定"已全部结案（2026-11，`docs/151` §2.2）**。两条互相独立的证据：
> ① `fixtures/name_to_addr.tsv` 的**双向唯一** `(file,line,col)` 锚给出 `draw`/`ready`/`process`；
> ② 从 `.so` 自己复算 `panic::Location`（`tools/addr_probe.py locs`）：三个算法方法各带**不同**行号
> （`:84`/`:218`/`:254`），而四个胶水函数**都只带 `src/graphwar_plane.rs:68:1`**——那是 gdext 生成的
> `ImplementsGodotApi` / `_::__init` 那一层 `impl` 的锚。arm64 `.symtab` 里 `graphwar_plane` 的胶水
> 符号正好**四个**且按地址序对位：`0x4b8e60 __register_methods`、`0x4b8ff0 __register_constants`、
> `0x4c2000` / `0x4c21c0` `_::__init::__inner_init`。
> ⚠ **方法级仍是推断**：`__register_methods` 与 `__register_constants` 的**具体配对**只有"地址序"
> 一条间接依据（`docs/151` §3.5）。胶水函数不进复原分母。

## 2. 已观测：棋盘尺寸

`0x5b5df0` 里有两处直接可读的尺寸常量：

```c
/* 0x5b5df0 +0xa9 附近 */
FUN_00599050(fVar37 * 0.5, extraout_XMM1_Da * 0.5, fVar37 / 50.0, ...);
                                       /* ^^^^^^^^^^^ 网格列数 = 50 */

/* 0x5b5df0 +0x2b0 附近 */
dVar38 = (dStack_68 - (double)*(uint *)(lVar30 + -4)) * 30.0;
                                       /* ^^^^ 行数/纵向比例 = 30 */
```

**结论（观测）**：平面按 **50 × 30** 布网格，与 `04-path-sampling.md` 里棋盘硬边界
`|x| ≤ 25`、`|y| ≤ 15`（即宽度 50、高度 30）完全吻合——两处独立证据互证。

那条 `(dStack_68 - (double)*(uint *)(...)) * 30.0` 后面紧跟 0…1.8e19 的饱和转换链，
说明它把浮点结果截断成 `u64`（Ghidra 把这串饱和 cast 展开成了显式比较）。

## 3. 已观测：`_INIT_9` 确认归属

`0x5bcab0` 是典型 Rust lazy static 初始化：`LOCK`/`UNLOCK` 上的三态判断 +
`called \`Result::unwrap()\` on an \`Err\` value` + 指向 `PTR_s_src_graphwar_plane_rs`
的 panic 位置。这坐实了 `src/graphwar_plane.rs` 的归属，也说明该模块有自己的
静态初始化（大概率是网格/材质等全局资源）。

## 4. 已解出：游戏单位 ↔ 像素 的变换

函数 **`0x4be3e0`**（REA 地址 `0x5be3e0`，虚地址 + `0x100000`）。
它接收一个实体（`param_2`：`[tag, x, y, size]`），产出屏幕上的一个**正方形框**。

```c
if ((uVar7 != 0x28) && (uVar7 != 0x29)) { panic }   /* 只接受两种实体类型 */

dVar9  = (double)FUN_00a30650(param_2[3]);           /* size（半径/缩放） */
dVar10 = (dVar9 * 1000.0) / 50.0;                   /* 半径 -> 像素 */
iVar5  = (int)dVar10;                               /* 带饱和截断 */

auVar12 = (double)param_2[1] * 1000.0;              /* x */
auVar12 = (double)param_2[2] * 1000.0;              /* y */
auVar12 = divpd(auVar12, (50.0, 50.0));             /* 见下 */
dVar11 = auVar12.x + 500.0;                         /* 屏幕 x */
dVar10 = auVar12.y + 300.0;                         /* 屏幕 y */

/* 结果是一个矩形：中心 ± 半径 */
rect = { cx - r, cy - r, cx + r, cy + r };
```

`_DAT_0029ce00`（Ghidra 地址；虚地址 `0x19ce00`）的内容是 **`(50.0, 50.0)`**。

### 4.1 由此得到的变换式（观测）

```
px = x * 1000 / 50 + 500  =  20x + 500
py = y * 1000 / 50 + 300  =  20y + 300
r_px = size * 20
```

| 量 | 值 | 说明 |
|---|---|---|
| 画布 | **1000 × 600 px** | 由中心 `(500, 300)` 与边界推出 |
| 比例 | **20 px / 游戏单位** | `1000/50` |
| x 范围 | `[-25, 25]` → `[0, 1000]` | 与 `04-path-sampling.md` 的 `MAX_ABS_X = 25` 一致 |
| y 范围 | `[-15, 15]` → `[0, 600]` | 与 `MAX_ABS_Y = 15` 一致 |

**注意 y 的方向**：`y = +15` 映射到 `py = 600`（画布底部），没有取负。
所以要么游戏坐标系 y 向下为正，要么这个节点本身被翻转——**已在 §6 结案**：
扩展内无翻转，屏幕朝向属场景层。

### 4.2 附属结论

- 只接受 tag `0x28` / `0x29` 两种实体；其含义未知（可能是士兵/障碍/目标之一对）。
- 框是**正方形**（`±r` 双向），说明"半径"在这里是各向同性的包围盒，不是碰撞用的圆。
  这与 §3.5 的 `AddObstacleEvent` / `DestroyObstacleEvent` 里 `pos_x/pos_y/radius`
  三件套吻合，暗示障碍物用同一套（推断）。


## 5. 命中判定：不是几何，是位图查表

模块归属（观测）：`0x3f11e0` 与 `0x3f15b0` 都带 `src/graphwar_obstacle_manager.rs`
的 panic 位置；`0x3c2bc0` 同时被 `obstacle_manager` 与 `shot_calculator` 引用。

### 5.1 掩膜的形状

```
一张 1000 × 600 的字节数组     index = py * 1000 + px
0xFF  = 空
其他  = 占据（障碍物/士兵）
```

- `0x4f15b0(param_1, param_2)` 是**单点测试**：把 `(x, y)` 换成像素，取 `mask[py*1000+px]`，
  返回 `!= 0xFF`；**越界直接算命中**（默认返回 1）。
- `0x4f11e0` 是**光栅化**：把实体按半径画成实心圆写进同一张掩膜
  （伪代码里能看到 `sqrt(r² - dy²)` 求半弦，再逐行填 `x±dx`，并夹在 `x<999`、`y<600`）。
- 掩膜放在一个**带锁**的结构里（`LOCK`/`UNLOCK` + `Result::unwrap` 的 panic 路径），
  说明是多线程共享的可变状态，不是每帧重建的临时量。

### 5.2 掩膜的创建与归属（已更正）

构造点：函数 **`0x523020`**（虚地址），伪代码为：

```c
ptr = alloc(600000, 1);
if (!ptr) abort();
memset(ptr, 0xFF, 600000);     /* 初始值 = 全 0xFF = 全空 */
...
hdr = alloc(0x30, 8);          /* strong=1, weak=1, cap=600000, ptr, len=600000 */
```

即：**600000 字节、初始化为 `0xFF`、包在引用计数容器里**。
`0x30` 头里的 `1, 1, 600000, ptr, 600000` 对应 strong/weak/cap/ptr/len，
说明它是 `Arc<Vec<u8>>` 一类的共享缓冲。

**调用者**：`0x3f2360`，模块 **`graphwar_obstacle_manager.rs`**。

于是职责链条是（观测）：

| 阶段 | 位置 |
|---|---|
| 创建（600000 字节，`0xFF`） | `0x523020`，由 `obstacle_manager` 的 `0x3f2360` 调用 |
| 写入（光栅化） | `0x4f11e0`（`obstacle_manager`） |
| 查询（点测试） | `0x4f15b0`（`obstacle_manager`） |

> **更正（本轮的自我纠错）**：上一轮本文件写过"掩膜由 `play_screen_control`
> `0x422070` 分配持有"。**那是错的**，两处都错：
> ① 地址换算错了——`600000` 是**文件偏移**，`.text` 段的偏移与虚地址差 `0x1000`
> （`.text` 偏移 `0x37a940`，虚地址 `0x37b940`），我直接当虚地址用了；
> ② 因此模块归属也跟着错了。正确做法是用 ELF 段表换算（`sec.addr + (off - sec.offset)`）。
>
> 更正后 6 处 `600000` 全部落在 `0x523020`，归属 `obstacle_manager`——
> 与"光栅化和点测试都在 `obstacle_manager`"是一致的，反而更自洽。

### 5.3 掩膜 API 的对拍结果

两个 API 都做了与真二进制的比较（`tools/mask_api_check.py`）：

| API | oracle | 用例 | 差异 |
|---|---|---|---|
| 单点测试 `0x4f15b0` | unicorn 调用真二进制（伪造上下文） | **300 个随机点**（含越界） | **0** |
| 光栅化 `0x4f11e0` | 同上 | 6 组随机位置/半径 | **0 像素** |

点测试的上下文是这样伪造的（观测得到的布局）：

```
ctx[0x18] -> inner
inner[+0x10] = 锁字, +0x14 = 毒标志, +0x20 = 数据指针, +0x28 = 长度
```

顺带确认了一条坐标细节：游戏坐标 `-0.05` 映射到像素 **499**（不是 498），
即 `-0.05*20+500 = 499.0` 后**向零截断**。这条已写成单元测试。

至此"创建 / 填充 / 查询"三段全部与二进制一致。

### 5.4 完整链路（观测 + 推断）

```
障碍物/士兵坐标  --(0x4f11e0)-->  1000×600 掩膜
子弹点序列每一点  --(0x4f15b0)-->  命中？  -->  是则停下
```

`0x4f15b0` 里的坐标换算与 §4 完全一致（`*1000/50 + 500/300`），
所以**点序列与掩膜在同一像素空间**——这就是为什么 `04-path-sampling.md` 采出来的点可以直接拿来判定。

### 5.5 谁在调用掩膜测试（观测）

`0x4f15b0`（Ghidra；名字 = `GraphwarObstacleManager::is_obstacle`）的直接调用者**有 7 个**（2026-11 复扫全部可执行段的 `call rel32`；
本行原写"只有三个"，实测漏了 4 个 `setup_level_*`）：

| Ghidra 地址 | 虚地址 | 模块 | 说明 |
|---|---|---|---|
| `0x565a70` | `0x465a70` | `graphwar_level_generator.rs` | 生成关卡时避免重叠放置（由关卡开场驱动 `0x466d20` 调） |
| `0x567530` | `0x467530` | `graphwar_path_calculator.rs` | **`calculate_paths`**（§5.6 定名）；路径侧也要查掩膜 |
| `0x59eb90` | `0x49eb90` | `graphwar_level_manager.rs` | `setup_level_2`（唯一锚） |
| `0x59fea0` | `0x49fea0` | `graphwar_level_manager.rs` | `setup_level_4`（唯一锚） |
| `0x5a2dc0` | `0x4a2dc0` | `graphwar_level_manager.rs` | `setup_level_7`（唯一锚） |
| `0x5a6020` | `0x4a6020` | `graphwar_level_manager.rs` | `setup_level_12`（唯一锚）；**只**查掩膜，不调 `calculate_paths` |
| `0x5eb57d` | `0x4eb57d` | 未归属 | 位于某函数体内，未单独命名 |

`0x567530` 值得注意：它**不调用采样器 `0x3c2530`**（Ghidra `0x4c2530`），却调用掩膜测试，
所以它不是我们已对拍的那条纯算法，而是**带环境判定的另一条路径**。

> ⚠ **本节原写"它不调用 `calculate_path`（`0x4c2530`）"，这句自相矛盾**：
> `0x4c2530`（Ghidra）= ELF `0x3c2530` 是**采样器**（1,680 B，**零** Location 锚、名字未知；
> 另：它**零直接调用**，唯一入口是函数指针槽 `0x9bac98`，见 `docs/151` §2.5），
> 而 `calculate_path`/`calculate_paths` 这个名字在 2.0.60 上锚到的是 **`0x467530` 自己**
> （`02-module-map.md` §20.5 / §20.7 第 3、4 条）。⇒ 准确写法是"**不调用采样器 `0x3c2530`**"。
> 身份与用途见 §5.6、§5.7。

它内部的一处采样很有信息量（观测，`0x567530` 偏移附近）：

```c
local_78  = (double)(int)local_48          * 0.5 + 0.25;
dStack_70 = (double)(int)(local_48 >> 32)  * 0.5 + 0.25;
cVar10 = FUN_004f15b0(plVar11 + 3, &local_78);
```

把一个打包成 `i32i32` 的整数格坐标还原成**游戏坐标**时用了 `0.5 * idx + 0.25`。
若 `idx` 是 0.5 单位网格的编号，则 `idx*0.5 + 0.25` 正好是该格中心
（50×30 的棋盘 → 100×60 个格）。换算回像素就是每格 10 px。

~~**这提示碰撞扫描的步长可能是 0.5 游戏单位（10 px），而不是曲线自身的 0.01 弦长。**~~
→ **已否证（2026-11）**：这个 0.5 格是**关卡构造侧**的枚举（§5.6 的"连带更正"、§7 第 7 条），
子弹那一路仍是"弦长 `0.01` + 逐点查掩膜"。

> 状态：**推断，未证实**。`0x567530` 有 952 行且 Ghidra 标注
> `non_contiguous: true`（热冷代码分离），本次没有逐行读完，
> 所以"0.5 单位扫描"只能算由这一处除法/偏移推出的假设，需要单独验证。

### 5.6 `0x567530` 的身份：**就是 `GraphwarPathCalculator::calculate_paths`**（裁定 A）

> **口径先说清**：本文件里 `0x5xxxxx` 是 **Ghidra/REA 地址**、`0x4xxxxx` 是 **ELF 虚地址**，
> 恒差 `0x100000`。所以 **Ghidra `0x567530` = ELF `0x467530`**（§5.5 的表格就是这么换算的）。
> 上一版本节把它当成一个"未定名的通视检查"来推语义——**身份这一步就错了**：
> `0x467530` 从一开始就是本模块的 `calculate_paths`，不存在"另一个函数"。

**要裁的只有两选一**：**A** = 文档的 `0x567530` 只是 Ghidra 记法，指的就是 ELF `0x467530`；
**B** = 文档描述的是另一个函数、地址抄错了（那 7 个调用者只是同时调用两者）。
**裁定：A**，下面两条证据各自独立成立：

**两条独立证据**

| # | 证据 | 档位 |
|---|---|---|
| ① **名字锚** | `graphwar_path_calculator.rs` 自己的 **9 个** `panic::Location` 锚**全部**落在 `0x467530` 体内（`45:108 / 49:38 / 59:108 / 60:113 / 65:45 / 66:48 / 86:37 / 86:70 / 105:71`，全在 `+0x1138` 起的冷 panic 块）；x86 与 arm64 两侧锚集合逐个相同，arm64 符号表里该模块**只有** `GraphwarPathCalculator::calculate_paths` 一个符号（4,812 B / x86 5,408 B） | `观测` |
| ② **内部特征** | 本节旧表列的**四项观测全部命中的是 `0x467530`**（见下表 + 逐条反汇编）；且全 `.text` 里**同时**引用 `0.5`(`0x19ca70`) 与 `0.25`(`0x19c920`) 的函数**只有 `0x467530` 一个** ⇒ 假设 B（"描述的是另一个函数"）在二进制里没有候选 | `观测` |

**§5.5 引的那段 Ghidra 伪码，在 `0x467530` 上的逐条对应**（capstone 直读字节，`0x467bde` 起）：

```
0x467bde  cvtdq2pd xmm0, xmm0          ; (double)(i32,i32) 打包格坐标  ← local_48 / local_48>>32
0x467be6  mulpd    xmm0, [0x19ca70]    ; * 0.5    ← 全函数唯一一次引用 0.5
0x467bee  addpd    xmm0, [0x19c920]    ; + 0.25   ← 全函数唯一一次引用 0.25
0x467bf6  movapd   [rsp+0x150], xmm0
0x467bff  lea      rsi, [rsp+0x150]    ; &local_78
0x467c07  call     0x3f15b0            ; = Ghidra 0x4f15b0，掩膜单点测试
0x467c2b  test     al, al
0x467c2d  jne      0x468360            ; 命中 → 走另一支
```

⇒ `cVar10 = FUN_004f15b0(plVar11 + 3, &local_78)` 就是上面这几条指令。**地址从来没错，错的是身份判断。**

**内部特征复核（保留什么、更正什么）**

| 观测（本次复扫） | 保留 / 更正 |
|---|---|
| 全函数**唯一**一处 `0.5*idx + 0.25`（`0.5`、`0.25` 各只被引用 1 次） | **保留**（原观测正确） |
| 四个 SipHash 初始常量全在：`0x736f6d6570736575 / 0x646f72616e646f6d / 0x6c7967656e657261 / 0x7465646279746573`（各 4 次） | **保留**，但含义要收敛：能证的是"**内联的 `HashMap` 默认 hasher（SipHash-1-3）在此函数里**"，"查表/缓存"仍属推断 |
| 调用掩膜点测试 `0x3f15b0`，**1 处**（`0x467c07`） | **保留** |
| **不**调用采样器 `0x3c2530` | **保留**（原句把它叫 `calculate_path`，见 §5.5 的 ⚠） |
| 952 行、`non_contiguous` | **改为实测**：**5,408 B / 1,229 条指令**，冷块从 `+0x1138` 起（9 个锚都在那里） |
| 引用的浮点常量 | 只有 `0.25`、`0.5`、`±2147483648`（`i32` 饱和上下界）；**没有** `0.001 / 6.0 / 15.0 / 25.0 / 200.0`（与 `02` §20.6 一致 ⇒ 采样核心没被内联进来） |

**它到底算什么（推断，不选边）**：被调者的形状是清楚的——

| 被调者 | 次数 | 大小 | 名字（`name_to_addr.tsv`） | 作用 |
|---|---|---|---|---|
| `0x3f15b0` | 1 | 496 B | **`GraphwarObstacleManager::is_obstacle`** | 掩膜单点测试（已与真二进制对拍，§5.3） |
| `0x3c62b0` | 2 | 528 B | **`GraphwarPlanePosManager::get_position`** | 读一个平面坐标 |
| `0x3c66a0` | 2 | 880 B | **`GraphwarPlanePosManager::get_all_positions`** | 一次读全部平面坐标 |
| `0x46c9e0` / `0x46ebe0` | 2 / 1 | 544 B | 未命名（`graphwar_module_container.rs`，锚在第 30 行） | 取模块句柄；入口处 `test rax,rax; je 0x4686db`，而 `0x4686db` 正是 `45:108` 那个锚 ⇒ 一次带 `expect` 的取模块 |
| `0x43fd40` / `0x440280` / `0x4421a0` | 1 / 1 / 4 | 416 / 528 / 400 B | 未命名；全 `.text` **各只有本函数**一个调用者 | 本函数私有辅助（格集合 / 容器一类） |
| `0x94b340` | 1 | 144 B | —（4,703 个调用者） | panic / unwind 胶水 |

两种读法**都是推断**，本轮不选边（缺的证据写在段末）：

- **(a) 线段通视**（原读法）：把两点间线段按 0.5 格枚举，逐格查掩膜。
- **(b) 格上连通/可达**（本次新增候选）：被枚举的格坐标是从一个 **8 字节步长的数组**里
  按索引读出来的（`movsd xmm0,[rcx+rbx*8-8]` + `cvtdq2pd`，元素就是打包的两个 `i32`），
  **不是** Bresenham 沿线段增量算的；它同时要 `get_all_positions`（单位在哪）和
  `is_obstacle`（格上有没有障碍），还带一个内联 `HashMap`，而且"**每个关卡 `setup_*` 各调一次**"
  （§5.7）——更像在格图上做一次**连通/可达**计算（洪水填充 / 连通分量一类），
  而不是回答"这两点通不通"。

**要定案缺什么**：把 `0x467c2d` 两支之后的循环读完（那个数组是谁填的、`HashMap` 的 key 是什么）。
本轮只逐条读了入口 + 量化点 + 冷块，**没有**逐条读完全部 1,229 条指令，所以不选边。

> 连带更正：§5.5 末尾"碰撞扫描的步长可能是 0.5 游戏单位（10 px）"这个推论**不成立**，
> 理由见 §7 第 7 条——这个 0.5 格是**关卡构造侧**的枚举，不对局内子弹的碰撞扫描负责。


### 5.7 谁在调用它：**17 个调用点，全部是关卡构造**（旧表的 7 行作废）

用 capstone 扫**全部可执行段**（`.text` / `__lcxx_override` / `.plt`）的 `call rel32`，
指向 ELF `0x467530` 的指令**共 17 条**，落在 **17 个不同函数**里；`jmp rel32`（尾调用）**0 条**。
把每个函数起点喂给 `LocXrefs.locs_of_func()`，取所引用 `panic::Location` 的**文件名众数**
即模块（17 个函数的众数票都是**单一文件全票**，没有分裂）：

| # | 调用点 | 函数起点 | 名字（`name_to_addr.tsv`，均为**双向唯一锚**） | 模块 | `src/文件.rs:行` |
|---|---|---|---|---|---|
| 1 | `0x466207` | `0x4661a0` | `GraphwarLevelGenerator::generate_level` | `graphwar_level_generator.rs` | `:94` |
| 2 | `0x49ee5f` | `0x49eb90` | `GraphwarLevelManager::setup_level_2` | `graphwar_level_manager.rs` | `:293` |
| 3 | `0x4a014f` | `0x49fea0` | `setup_level_4` | `graphwar_level_manager.rs` | `:441` |
| 4 | `0x4a0e1a` | `0x4a0db0` | `setup_level_5` | `graphwar_level_manager.rs` | `:540` |
| 5 | `0x4a1e44` | `0x4a1cd0` | `setup_level_6` | `graphwar_level_manager.rs` | `:615` |
| 6 | `0x4a306f` | `0x4a2dc0` | `setup_level_7` | `graphwar_level_manager.rs` | `:721` |
| 7 | `0x4a3f5d` | `0x4a3df0` | `setup_level_8` | `graphwar_level_manager.rs` | `:817` |
| 8 | `0x4a4cea` | `0x4a4c80` | `setup_level_9` | `graphwar_level_manager.rs` | `:918` |
| 9 | `0x4a54fd` | `0x4a5390` | `setup_level_10` | `graphwar_level_manager.rs` | `:995` |
| 10 | `0x4a59aa` | `0x4a5940` | `setup_level_11` | `graphwar_level_manager.rs` | `:1099` |
| 11 | `0x4a653d` | `0x4a63d0` | `setup_level_13` | `graphwar_level_manager.rs` | `:1258` |
| 12 | `0x4a741a` | `0x4a73b0` | `setup_level_14` | `graphwar_level_manager.rs` | `:1362` |
| 13 | `0x4a838a` | `0x4a8320` | `setup_level_15` | `graphwar_level_manager.rs` | `:1445` |
| 14 | `0x4aa074` | `0x4a9f00` | `setup_level_17` | `graphwar_level_manager.rs` | `:1590` |
| 15 | `0x4ab02a` | `0x4aafc0` | `setup_level_18` | `graphwar_level_manager.rs` | `:1704` |
| 16 | `0x4abf6a` | `0x4abf00` | `setup_level_19` | `graphwar_level_manager.rs` | `:1785` |
| 17 | `0x4aceaa` | `0x4ace40` | `setup_level_20` | `graphwar_level_manager.rs` | `:1867` |

**分布**：`graphwar_level_manager.rs` **16** / `graphwar_level_generator.rs` **1** / 其它 **0**。
`graphwar_game_state_manager` / `graphwar_shot_calculator` / `graphwar_game_server` /
`graphwar_computer_player_manager` / `graphwar_plane` 一个都没有。

**裁定（本篇最该被引用的一句）**：**对局路径（开火 → 弹道 → 命中 → 回合）不经过它，
不需要为实现弹道/命中而复原它。** 它是**关卡构造/校验**专用：
`generate_level` 生成关卡时调一次；21 关的 `setup_level_N` 里 **16 关**各调一次
（漏掉的是 **0 / 1 / 3 / 12 / 16** 这 5 关——其中 `setup_level_12`（`0x4a6020`）是
**直接查掩膜**、不走本函数，见 §5.5 的表）。

> 两件事先说清，免得被误读：
> ① 「不在对局路径上」≠「不属于复原范围」——按 `AGENTS.md` §0 第 1 条，关卡构造本身就是源码，
>    这 17 个调用者全在复原分母里。本条只回答"**要不要为弹道/命中实现它**"：不要。
> ② 「直接调用只有关卡侧」必须再排一次**间接派发**才算结论，见下。

#### 它会不会被间接调用？（三种取址形态都查了，**没有**）

`AGENTS.md` 警告过：Rust 大量函数指针派发，"直接调用为零 ≠ 没被使用"。所以除了 `call rel32`，
取址的三条路也全查了（本版 `.rela.dyn` 的 **24,501** 条 `R_X86_64_RELATIVE` 逐条扫）：

| 取址形态 | `0x467530` 命中数 |
|---|---|
| `R_X86_64_RELATIVE` 槽（vtable / `Box<dyn Fn>` / 函数指针表）的 addend | **0** |
| `lea r,[rip+X]`、`mov r64, imm64`（`.text` + `__lcxx_override` + `.plt`） | **0** |
| `call rel32` / `jmp rel32` 立即数 | **17 / 0** |

**正对照**（证明"0 命中"不是方法失灵）——同一遍扫描里，真正走函数指针的东西**都**在槽表里：

| 函数 | 槽 |
|---|---|
| 采样器 `0x3c2530` | `0x9bac98`（与 `05-shot-pipeline.md` §1 记的地址一致） |
| 开火结算 `0x3c2bc0` | `0x9bacb0` |
| `generate_level` `0x4661a0` | `0x957fc8`（旁边 `0x957fc0` 是 32 B thunk `0x47b4b0` 的槽，thunk 体内 `call 0x4661a0`） |

⇒ 函数指针形态在这份 `.so` 里是**可观测的**，而 `calculate_paths` 一个槽都没有：
它**只**能被上表那 17 条 `call` 调用，没有第四种入口。

**复跑方式**（本轮新增脚本，一条命令重算上表）：

```bash
../.venv/bin/python tools/los_callers.py 0x467530            # 调用者 → 模块 / 名字
../.venv/bin/python tools/los_callers.py 0x467530 --callees  # 被调者 → 模块
```

**保留的部分**：它确实是"带环境判定的代码"（查掩膜 + 读平面坐标），不是纯算法。
**撤回的部分**两条：① **身份**——它就是 `calculate_paths` 自己，不是"另一条路径"；
② **规模与消费者**——不是"7 个调用者、语义笼统的通视检查"，而是
"17 个调用者、全部是 `setup_level_N` / `generate_level` 的关卡构造"。
教训再加一条：**先查名字锚点，再谈用途**——§5.5 把一个有 9 个锚的函数当"未命名函数"推语义，
后面每一句都跟着错，连"它不调用 `calculate_path`"都成了循环论证。


### 5.8 这条结论的分量

它把“命中怎么算”从猜想变成了机制：**没有距离/线段求交，只有逐点查表**。
由此可以预期（推断，未证实）：
- 命中精度受限于 **1 px**（20 单位/像素的 1/20 游戏单位）；
- 子弹"擦过"实体边缘时判定偏硬，因为掩膜是二值；
- 掩膜越界当命中，等价于棋盘外一律视为阻挡。

### 5.9 光栅化：已实现对拍通过

`0x4f11e0` 的签名经确认是**自由函数**，不依赖上下文对象：

```c
void f(double x, double y, double size, long mask_ptr, ulong mask_len, byte fill)
```

因此可以用 unicorn 直接调用它当 **oracle**（`tools/mask_check.py`），
把 Rust 实现与真二进制**逐字节**比较。结果是 **5 组用例全部 0 差异**。

算法两遍：

1. **逐行硬填**：`row = py + dy`（`dy ∈ [-r, r]`，`r = (int)(size*1000/50)`），
   半宽 `hw = (int)sqrt(r² − dy²)` —— **截断，不是四舍五入**；
   填 `[px−hw, px+hw]`，两端钳到 `[0, 999]`，`row` 不在 `[0,600)` 则跳过。
2. **抗锯齿环**：对 `dx²+dy² ≤ (r+1)²` 且 `|dx| > hw` 的像素，
   `coverage = |dist − r|`，`new = (1−coverage)·fill + old·coverage`，钳到 `[0,255]`。

`fill` 是**参数**，所以掩膜里不只有 `0x00/0xFF`，边缘是一串覆盖率值
（实测出现过 `0x06 0x19 0x1f 0x39 0x3f 0x64 0x96`）。这也是为什么
"占用"只能是 `!= 0xFF` 而不是 `== 0x00`。

> **更正（两次自我纠错）**：本文件先写过"光栅化用 `f64::round`"，那是读局部伪代码推错的；
> 后来按掩膜反推改成"截断"。**最终身份由活体 oracle 确定**（`tools/frida_live.js`，
> 在真实游戏进程里调用 `0x9302b0`）：
>
> ```
> 2.7 → 2    2.3 → 2    -2.7 → -3    8.718 → 8      ⇒ 是 floor，不是 round
> ```
>
> 对光栅化结论无影响：那里的输入是 `sqrt(...) ≥ 0`，floor 与向零截断等价，
> 逐字节对拍依然成立。但函数身份必须写准。
>
> 教训：取整这类细节**必须用输入输出对拍**，且"对拍"要尽量取真进程，
> 不要靠读一个函数的片段下结论。

## 6. y 轴方向：这一层的结论

这个悬案值得单独写清楚，因为它容易被误解成"还没搞懂"。

**扩展 `.so` 里能确定的部分（观测）**：整条链路只有**一个**仿射映射，
而且处处一致——

| 用途 | 代码位置 | 用的是同一个式子的什么形式 |
|---|---|---|
| 实体画方框 | `0x4be3e0` | `py = 20y + 300` |
| 光栅化进掩膜 | `0x4f11e0` | `py = 20y + 300` |
| 单点碰撞测试 | `0x4f15b0` | `py = 20y + 300` |

三处**完全同构**，没有一处出现 `-y` 或 `300 - 20y`。所以在扩展内部，
**`y` 增大 ⇒ `py` 增大**，没有翻转。

**扩展之外的部分（未验证）**：Godot 的屏幕坐标 y 向下。因此
「`y=+15` 显示在上还是下」取决于**场景节点**（`.scn`）是否有 `scale.y = -1`
一类的变换，或者相机是否翻转。这属于资源包（`Graphwar.pck`）范畴，
不在 `.so` 里，本仓库没有解析二进制 `.scn`。

**所以正确的说法是**：
- 扩展的坐标语义**已确定且自洽**；
- 「屏幕上上下」是**场景资源**的问题，尚未验证，但**不影响复刻**——
  只要复刻沿用同一个映射，像素结果与游戏一致。

这条区分很重要：把"未知"限定在它真正所在的层，
而不是让一个已经确定的结论看起来悬而未决。
## 7. 未知（下一步要回答的）

1. ~~**y 轴方向**~~ → **在扩展层面已结案，剩下的是场景问题**，见 §6。
2. tag `0x28` / `0x29` 各自代表什么实体。
3. 士兵半径的**游戏单位**值（决定命中判定松紧）：`size` 来自 `param_2[3]`，
   但它的来源（配置常量？）尚未追。
4. 50×30 网格的**绘制**是否用同一比例（`0x5b5df0` 里的 `size/50.0`）。
5. 子弹动画：点序列（`04-path-sampling.md`）如何映射到屏幕，按索引还是按弧长推进。
6. ~~命中判定是否就是"点落进 ±r 方框"~~ → **已否证**：真实机制是 §6 的位图查表。
   方框（§4）只是另一处用途（UI/高亮），不是判定器。
7. ~~**碰撞扫描步长是不是 0.5 单位**~~ → **已否证（2026-11）**：`0x567530` 的
   `0.5*idx + 0.25` 属于**关卡构造侧**的格枚举（`calculate_paths`，§5.6），
   而且它**不在对局路径上**（§5.7 的 17 个调用者全是 `setup_level_N` / `generate_level`）。
   子弹那一路的扫描仍是"采样弦长 `0.01` + 逐点查掩膜"（§5.4），没有 0.5 单位步长的证据。
8. ~~`0x567530` 与 `0x4c2530` 的关系~~ → **已答**：`0x567530`(Ghidra) = `0x467530` =
   `GraphwarPathCalculator::calculate_paths`（9 个锚，§5.6），关卡构造专用；
   `0x4c2530`(Ghidra) = `0x3c2530` 是**采样器**（1,680 B，零 Location 锚、名字未知；
   零直接调用，只经函数指针槽 `0x9bac98` 被调 —— `docs/151` §2.5），
   **开火时真正用的是它**——它经函数指针槽 `0x9bac98` 被间接调用
   （`05-shot-pipeline.md` §1；本轮的槽表复核再次确认）。

## 8. 方法学备忘（踩过的坑）

- **不要直接 grep 浮点常量**：`decompile_all` 产出的每个文件头部都写着
  `provider: Ghidra 12.1.4`，`12.1` 会被当成函数内常量统计，污染结果。
  统计前先跳过文件头注释。
- 归属判断必须以 **Ghidra 函数表**为准；旧的 `.eh_frame` 表（`02-module-map.md` §12）
  会导致找错函数。
- 大函数（960 行）里塞满了内联的 hashmap 迭代，可读性差；优先从**小函数**
  和**常量**入手定位语义，再回到大函数验证。
- **反编译产物里的 `_DAT_xxxx` 是 Ghidra 地址**，直接按文件偏移去读会读到垃圾
  （我第一次就把它读成了 `50505050…`）。读原始字节要减 `0x100000`。
- 找"谁在用某个常量"比在大函数里翻有效得多：见 `tools/const_xrefs.py`。
  用它定位坐标变换只花了两次查询，而读 960 行主例程反而没有进展。


---

## 9. 动态掩膜假设：**被数据否定**（原 `38-dynamic-mask`）

> 全文：[`archive/38-dynamic-mask.md`](archive/38-dynamic-mask.md)。

### 9.1 数据

同一关 4 发，其中两发各带一次 `QueueDestroyObstacle`：

| # | 射手 | 函数 | 抓包终点 x | 摧毁点数 |
|---|---|---|---|---|
| 0 | 230 | `0.00` | `1.050` | 1 |
| 1 | 233 | `abs((11.66-x))` | `-24.996` | 0 |
| 2 | 230 | `0.00` | `1.603` | 1 |
| 3 | 234 | `(exp(x)*(3.34-x))` | `-3.583` | 0 |


## 10. 障碍被摧毁的真相：**挖洞**，不是移除（原 `39-punch-hole`）

> 全文（活体 hook 的逐次调用分布）：[`archive/39-punch-hole.md`](archive/39-punch-hole.md)。

### 10.1 决定性证据（活体 hook）

hook 光栅化函数 `0x3f11e0`（签名 `f(x, y, size, mask_ptr, mask_len, fill)`），
一局里 28 次调用的 `fill` 分布：

```
fill=0x00 : 20 次   ← 画障碍
fill=0xFF :  8 次   ← 擦除！
```

`fill=0xFF` 的那些调用：

```
(-19.88, -2.50, r=0.5, fill=0xFF)
(  7.40, -7.01, r=0.5, fill=0xFF)
```

⇒ **被摧毁的障碍不是整块移除，而是在命中点用 `fill=0xFF`、半径 `0.5` 挖一个洞。**

这也解释了 `QueueDestroyObstacle.radius` **恒为 0.5**——它就是洞的半径。


## 11. 命中判据的地址面：`is_obstacle` 与它的两处内联（2026-11-07，`dispatch/17`）

§5 说"命中判定不是几何，是位图查表"，本节把那条结论落到指令上，并划清"谁用这个判据"。

**独立函数**：`GraphwarObstacleManager::is_obstacle` = x86 **`0x3f15b0`–`0x3f179c`**
（arm64 `0x425474`–`0x425684`，未 strip，符号名直接给）。判决就两条指令：

```text
0x3f1697  cmp byte ptr [rax + rdi], 0xff     ; rax = 掩膜基址, rdi = row*1000 + col
0x3f169b  setne al                            ; != 0xFF ⇒ 命中
```

越界（`col > 999` / `row > 599`）在 `0x3f166b` / `0x3f1673` 处提前 `ja 0x3f169e` 返回 **1**，
即**画布外算命中** —— 与 `plane::is_occupied` 的 `if !in_canvas { return true }` 同义。

**对局链没有调用它，是内联的**：全 `.text` 扫"`mulsd 1000 / divsd 50 / addsd 500|300`"三元组，
只命中 7 处 —— `calculate_shot_results`（`0x3c2bc0`）里 6 处（三对 x/y：`0x3c37ee`+`0x3c3831`、
`0x3c39b6`+`0x3c39f6`、`0x3c4eab`+`0x3c4eeb`），加 `GraphwarPlane::obstacle_partial_update_event`
（`0x4be3e0`）里 1 处（`0x4be425`，画笔/擦除的坐标换算，不是碰撞判据）。
⇒ **弹道撞不撞障碍只看掩膜**；`is_obstacle` 的直接调用点（x86 `addr_probe.py callers 0x3f15b0`，
共 9 处）**没有一处**在射击链里：`0x465a70`×3（关卡生成）、**`0x467530` = `calculate_paths`**×1、
`0x49eb90/0x49fea0/0x4a2dc0/0x4a6020/0x4eb450` 各 1（关卡/实体/绘制侧）。
arm64 侧同一结论（符号名直接可读）：`place_entity`×3、`calculate_paths`×1、
`setup_level_2/4/7/12`、`effect_drawer::step_effect`×1 —— **对局不经过它**。

⚠️ 口径：`src/plane.rs` 的注释把这两个函数写成 `0x4f11e0` / `0x4f15b0`（**Ghidra** 口径），
与本节 `0x3f11e0` / `0x3f15b0`（**ELF** 口径）是同一对函数，差 `0x100000`。别当两处。

重复报文（"一次挖洞发 2 条"）的成因、以及我方内核"只发 1 条"的差异登记，见
[`155`](archive/155-round-log.md) §30.5–§30.6。

## 12. 掩膜的持有者与生命周期（结 §7 那条「未知」；2026-11-26，任务 T14）

> 结的是旧版 `docs/00` §3「掩膜的持有者与生命周期 = 未知（带锁结构，不知谁在何时重建）」。
> 一次性复算：`tools/unknowns_report.py --only mask`（产物 `fixtures/unknowns_mask.tsv`）。
> 地址是 **ELF vaddr**（= RVA），**不要** `±0x100000`。（本节编号说明见文末。）

### 12.1 一页结论

| # | 问题 | 答案 | 档 |
|---|---|---|---|
| ① | 谁持有？ | **`GraphwarObstacleManager` 的 `self+0x18`** 指向的那块 `ArcInner`：`+0x00` strong / `+0x08` weak / `+0x10` **`Mutex` 锁字（u32）** / `+0x14` 中毒标志 / `+0x18` cap / `+0x20` 数据指针 / `+0x28` len = 600000 | **观测**（三处函数共同的取锁序，见 12.2） |
| ② | 谁创建？ | `0x523020`：`alloc(0x927c0 = 600000, 1)` + `memset(0xFF)` → 包进上表那个 0x30 字节的 `ArcInner`；调用者 = **`0x3f2360`（`graphwar_obstacle_manager.rs:208`，即 manager 的构造）**；再往上 = **`GraphwarGameClient::new`（`0x517690`，`src/graphwar_game_client.rs:53–60`）** 与 **`0x4500c0`（`src/graphwar_game_server.rs:219–222`）** | **观测** |
| ③ | 什么时机**重建**？ | **没有"每帧重建"**。三条时机：**(a) 关卡构造时整表建一次**：`0x466c40`（`src/graphwar_level_generator.rs:179–180`）→ `0x3f1e50` → 每条 `0x3f17a0` → 光栅化 `0x3f11e0`；**(b) 事件驱动增量写**：事件分派 `0x3e2830` @`0x3e414c` → `0x3f17a0`（加一个）/ @`0x3e43b1` → `0x3f1b30`（挖洞）；**(c) tick 驱动挖洞**：`0x3f1d30`（`graphwar_obstacle_manager.rs:295`，按 tick 取队列）→ `0x3f1b30` | **观测** |
| ④ | 谁读？ | `0x3f15b0`（`is_obstacle`，单点查表：`cmp byte [mask + row*1000 + col], 0xff`）。**对局链不直接调它**，`0x3c2bc0` 里内联同一套 `1000/50/500` 换算（§11） | **观测** |
| ⑤ | 会不会整体重建？ | **未观测到任何"清空 + 逐条重铺"的整表重建**。`0x3f1e50` 那个"按列表"入口事实上是"逐条加"，**不先清零** ⇒ 同一 manager 上重复调用会叠加（**推断**：除非调用前有别的清空路径，未找到） | **观测（负结果）+ 推断** |
| ⑥ | 早先记的 `0x523020` 归属 | 复核确认：600000 的 `alloc` + `memset 0xFF` 就在 `0x523020`（`0x52307a mov edi,0x927c0` / `0x523096 mov edx,0x927c0` / `0x52309e mov esi,0xff`），由 `graphwar_obstacle_manager.rs:208` 的构造调用 —— **§5.2 那条更正成立** | **观测** |

### 12.2 三处共同的取锁序（逐指令，`0x3f15b0` / `0x3f17a0` / `0x3f1b30` 一模一样）

```text
0x3f17b4  mov   r15, qword ptr [rdi + 0x18]      ; self+0x18 → 掩膜的 ArcInner 指针
0x3f17b8  lea   rbx, [r15 + 0x10]                ; 锁字在 +0x10
0x3f17c3  lock cmpxchg dword ptr [r15 + 0x10], ecx ; ★ Mutex::lock（eax=0 期望 → ecx=1）
0x3f17cf  jne   0x3f189d                         ; 抢不到 ⇒ 走 futex 慢路径
0x3f17ee  movzx eax, byte ptr [r15 + 0x14]       ; +0x14 = 中毒（poison）标志
0x3f17fb  mov   rdi, qword ptr [r15 + 0x20]      ; +0x20 = 数据指针（600000 字节）
0x3f17ff  mov   rax, qword ptr [r15 + 0x28]      ; +0x28 = 长度
0x3f1817  call  0x3f11e0                         ; → 光栅化（写）
```

> **T69 更正（2026-11-27）· 两处引文写错（结论"Mutex 锁字在 +0x10、抢不到走 futex 慢路径"不变）。**
> 1. 原文 `0x3f17c3 lock cmpxchg dword ptr [r15 + 0x10], 1` —— **新值是 `ecx`，不是立即数 `1`**。
>    实测：`0x3f17b8 lea rbx,[r15+0x10]` → `0x3f17bc mov ecx,1` → `0x3f17c1 xor eax,eax` →
>    `0x3f17c3 lock cmpxchg dword ptr [r15+0x10], ecx` → `0x3f17c9 … jne 0x3f189d`。
>    ⇒ `1` 这个数来自前一条 `mov ecx,1`，期望值 0 来自 `xor eax,eax`。
> 2. 原文 `0x3f17bd`（`docs/06`/本节旧写法里出现过）**不是指令边界**：`0x3f17bd` 落在 `mov ecx,1`
>    的第 2 字节上（`addr_probe dis 0x3f17bd` 会解出 `add dword ptr [rax], eax` 这种垃圾）⇒ 引用该段必须从
>    `0x3f17b4`（`mov r15,[rdi+0x18]`）或 `0x3f17c3` 起。
>
> 复跑：`python3 tools/addr_probe.py dis 0x3f17b8` / `dis 0x3f17c3`。

`is_obstacle`（`0x3f15b0`）与挖洞（`0x3f1b30`）同样从 `[rdi+0x18]` 取、同样 `lock cmpxchg [r14+0x10],1`。
⇒ **"带锁结构"这个说法落实了：`ArcInner<Mutex<Vec<u8>>>`，锁字在 `ArcInner+0x10`。**
（`docs/08` §5.3 当时是用 unicorn 伪造上下文时猜出的同一组偏移，本轮在三个真函数里独立复核到。）

### 12.3 生命周期全图（谁在什么时候动这张掩膜）

```text
创建（一次）：
  GraphwarGameClient::new 0x517690 (graphwar_game_client.rs:53–60) ─┐
  0x4500c0 (graphwar_game_server.rs:219–222) ───────────────────────┤
                                                                    └→ 0x3f2360 (obstacle_manager.rs:208)
                                                                         └→ 0x523020  alloc 600000 + memset 0xFF
                                                                              └→ ArcInner{strong,weak,lock,poison,cap,ptr,len}

整表建（关卡构造时，一次）：
  graphwar_level_generator 0x466c40 (:179–180) → 0x3f1e50 ──逐条──→ 0x3f17a0 → 加锁 → 0x3f11e0（画圆进掩膜）

增量写（对局中）：
  事件分派器 0x3e2830 @0x3e414c → 0x3f17a0（加一个障碍）
  事件分派器 0x3e2830 @0x3e43b1 → 0x3f1b30（挖洞；r=0.5 的洞，见 §10）
  tick 队列   0x3f1d30 (:295)  → 0x3f1b30（按 tick 应用 QueueDestroyObstacle）

读（判定）：
  0x3f15b0 is_obstacle（直接调用者 9 个，**全在关卡构造/路径/绘制侧**，见 §11）
  对局内联：0x3c2bc0 里 6 处同样的 pixel 换算 + 直接查字节

销毁：Arc 引用计数（0x3f2360 里 strong/weak 的 inc/dec；弱引用 drop 胶水 = 0x400b00）
```

`0x3f2360` 还在体内 `call 0x3d38f0`（事件名 → 判别值）订阅了 **`tick_event`**（字面量 `0x1bfce0`
长度 10，`0x3f23d7` 起），所以 tick 驱动的挖洞（`0x3f1d30`）是**订阅来的**，不是谁每帧显式调。

### 12.4 这条对 `docs/05` §38.2「整批共用掩膜」的意义

`docs/05-shot-pipeline.md` §38.2 讨论"同批更早爆炸那几发是否已经挖了洞"时，把两种口径
（整批共用 / 逐发重解）列成待定。本节的结论给的是**写入时机**：掩膜只在
(a) 关卡构造、(b) 事件分派、(c) tick 队列 三处被写，**没有**"每发开火前重建"的路径
⇒ "批内共享同一张掩膜"在**写入侧**没有任何反证（谁在**什么时候**写出来仍然是 §10 的
`QueueDestroyObstacle.tick` 决定）。**这一条不改 §38.2 的结论**，只是把它的地形测清了。

### 12.5 仍未证的（照实写）

1. **`0x3f1d30` 的触发者**：直接调用者 = 0、函数指针槽 = 0（`docs/151` §2.5 那种"经订阅表"的形态），
   所以"订阅表里存的是哪个地址"没静态证据。**缺**：运行时 hook `subscribe_to_event` 的调用记录。
2. **`0x3f1e50`（按列表）的 `esi` 参数**（`mov ebp, esi`）语义未定，看着像"要不要先清空"；
   但函数里**没有** `memset`/清空循环 ⇒ 至少它自己不清。**推断**：清空在别处（未找到）。
3. **`0x4500c0` 的模块归属**：`panic::Location` 是 **`src/graphwar_game_server.rs:219–222`**，
   而 `docs/02` §17.4 把 `0x4500c0` 记在 `graphwar_server_connection_handler.rs` 名下 ——
   **两处不一致**，本节只按 Location 记（观测），`docs/02` 那一行留给能改 §17.4 的任务（本任务只能改 rank/LevelRules 行）。
4. **`self+0x18` 那一层之外还有没有第二份掩膜**（例如 `0x3c2bc0` 里是否先拷一份工作副本）：
   在 `0x3c2bc0` 里能看到 `0x3c3957 call 0x3f11e0`（它也调光栅化），但**内联的查表**是读哪一份
   没逐条读 ⇒ **未知**。

### 12.6 复跑

```bash
export GW2_TARGET_SO=$PWD/.reference/game/libgraphwarrust.so
$PWD/.reference/venv/bin/python tools/unknowns_report.py --only mask
$PWD/.reference/venv/bin/python tools/unknowns_probe.py fn 0x3f2360      # ctor + 调用者
$PWD/.reference/venv/bin/python tools/unknowns_probe.py dis 0x523020 --len 0x180
$PWD/.reference/venv/bin/python tools/unknowns_probe.py dis 0x3f17a0 --len 0x90
```

> **本节编号说明**：任务书写"追加 `## 8.`"，但 `docs/08` 的 §8 早已是「方法学备忘（踩过的坑）」，
> 追加 `## 8.` 会与新内容冲突 ⇒ 本节落成下一个空号 **§12**（§9/§10/§11 均在用）。
