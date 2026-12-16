# Graphwar II 复原端试玩

准备一份自己安装或下载的 **Graphwar II 2.0.60**。脚本支持原版 Windows 的 `Graphwar.exe`、包含它的原始 ZIP，以及 Linux 的 `Graphwar.pck`。三种任选其一。只读取资源，不运行原版 EXE，不加载包内 DLL，也不改动安装目录。

> **试玩前请留意日志隐私。** 原版与复原端默认在所有 IPv4 网卡监听 TCP 46868。能连到该端口的人无需登录就能读取 `/log`，其中可能有截图路径和本机用户名。端口被占或传入 `--logger-port 0` 时会换用系统分配的端口，服务仍在运行。请限制游戏进程的入站访问，避免把调试端口映射到公网。

更新源码后请先运行 `build.cmd` 或 `./build.sh`。`play.cmd` 和 `./build.sh --play` 只启动已有版本。玩家构建会省去开发自测接口，开发者运行 `selftest` 的方法见[构建说明](../docs/18-build.md)。

## Windows x64

1. 克隆仓库，或把仓库源码 ZIP 解压到可写目录。建议选较短的路径，例如 `D:\gw2`。
2. 在仓库根目录双击 **`build.cmd`**，从弹出的文件选择框选原版游戏文件。也可以直接把 `Graphwar.exe` 或游戏 ZIP 拖到 `build.cmd` 上。
3. 首次构建需联网。窗口会显示资源校验、工具准备、Rust 编译和 Godot 导入的进度。完成后自动启动。
4. 以后双击 **`play.cmd`** 直接玩。更新仓库后再跑一次 `build.cmd`，已有的资源通过校验后会复用。

首次构建使用系统 PowerShell。没有 Rust 时脚本会下载独立工具链，无需管理员权限、Visual Studio 或全局安装 Python。全新环境建议留出 4 GB 空间。Python、GitHub、Rust 工具链和 Cargo 依赖都有备用下载地址。

在命令提示符中也可以指定路径。

```bat
build.cmd "D:\Games\Graphwar II\Graphwar.exe"
build.cmd "D:\Downloads\GraphwarII-Win.zip" --build-only
build.cmd --select
build.cmd --offline --build-only
play.cmd
```

### 网络慢或下载失败

通常直接双击 `build.cmd` 即可。窗口会显示当前站点、下载进度和失败原因。

- **Python**　先连 python.org，再依次试[阿里云](https://mirrors.aliyun.com/python-release/windows/)和[华为云](https://mirrors.huaweicloud.com/python/3.14.11/)。等待响应或传输停顿 15 秒、单站总计超过 2 分钟、HTTP 报错或 SHA-256 校验失败都会换源。
- **GitHub**　Godot 压缩包优先从 GitHub 下载，失败后尝试 [gh-proxy.org](https://gh-proxy.org/)，所有来源都按同一 SHA-512 校验。Cargo 取不到锁定的 `minimp4.rs` 时也会用该代理。已有代理缓存可以直接复用。代理只接收上述公开资源的请求，不需要账号或令牌。
- **Rust 工具链**　Windows 需要独立工具链时，先试 `static.rust-lang.org`。连接或读取超时、文件损坏时自动换国内镜像。五个组件逐个核对 SHA-256，后续组件优先使用刚成功的站点。
- **Cargo 依赖**　Windows 和 Linux 都会先找可用的本地缓存。缺包时先用 Cargo 原有设置，索引或包下载失败后尝试国内镜像。保留 `Cargo.lock` 校验。

已知 Rust 官网直连困难时，可在仓库目录的**命令提示符（cmd）**里运行下面两行。若 GitHub 也慢，在构建前再执行 `set "GW2_GITHUB=proxy"`。

```bat
set "GW2_RUST=mirror"
build.cmd
```

PowerShell 中运行 `$env:GW2_RUST = "mirror"`，再运行 `.\build.cmd`。Linux 可运行 `GW2_RUST=mirror ./build.sh`。这些设置不改全局配置，关闭终端或取消变量即可恢复默认。

| 变量 | 默认值 `auto` | 跳过直连 | 关闭脚本的镜像回退 |
|---|---|---|---|
| `GW2_RUST` | 失败后依次尝试 RsProxy、中科大、上海交大 | `mirror`，也可用 `rsproxy`、`ustc`、`sjtu` 指定一个站点 | `direct` |
| `GW2_GITHUB` | GitHub 失败后使用代理 | `proxy` | `direct` |

两项可单独设置，互不影响。`GW2_RUST` 控制独立工具链和 Cargo 的 crates.io 依赖，`GW2_GITHUB` 控制 Godot 和 Git 依赖。都不改变游戏联机。下载中断后重新运行即可复用已校验的完整文件。

如果三个 Python 站点都失败，可手动下载 [python-3.14.11-embed-amd64.zip](https://mirrors.aliyun.com/python-release/windows/python-3.14.11-embed-amd64.zip)，原样保存到仓库下的 `.gw2-build\downloads\`，不用解压，再运行 `build.cmd`。脚本仍会校验文件。也可以设置 `GW2_PYTHON` 指向已有的 Python 3.9+ 可执行文件。

## Linux x86_64

准备 Python 3.9+、Rust 1.94+、Cargo 和 `cc`。在仓库根目录执行以下命令，Godot 4.7.2 可由脚本自动下载。

```bash
./build.sh "/path/to/Graphwar.pck"
./build.sh --play
```

也可以将路径换成 Windows 原版 EXE 或 ZIP。若源码 ZIP 解压后脚本缺少执行权限，使用 `bash build.sh`。

## 保存回放视频

回放界面可以保存截图。要把片段或摘要导出为 MP4，在**构建**时加 `--video-codecs`。本机需有 Rust、C/C++ 编译工具和 libclang。Windows 请使用装好 C++ 工具的本地 Rust 环境，自动下载的便携工具链不含这些组件。

- Windows 用 `build.cmd --video-codecs`。
- Linux 用 `./build.sh --video-codecs`。

首次构建也可附上游戏文件路径。之后仍用 `play.cmd` 或 `./build.sh --play` 启动。重新构建时要保留 `--video-codecs`。没有这项功能的客户端会在点击保存时提示，截图和播放仍可使用。

**片段**从当前画面开始，录到下一个剪辑点后停在该处。**摘要**从首个检查点开始，每张画面持续半秒。两者都没有音轨。导出时保持窗口大小不变。保存完成后界面会短暂显示文件名。桌面系统通常保存在“图片”目录的 `Graphwar` 子目录里，同一秒保存两段视频会使用同一路径。

## 指定开房端口

一般可以让系统自动选端口。想固定开房和战役使用的 TCP 端口时，在 `--` 后传入游戏参数。以下示例使用 35245。

- Windows 用 `play.cmd -- --server-port=35245`。
- Linux 用 `./build.sh --play -- --server-port 35245`。

局域网搜索用的是另一个 UDP 端口。需要更改时，在同一个 `--` 后再加 `--broadcast-port=43000`，同局域网的测试者需设置相同的广播端口。

用 `play.cmd -- --help` 或 `./build.sh --play -- --help` 查看游戏参数。一个选项只能传一次。重复、拼错或端口越界会让整组游戏参数回到默认值。原版命令行的 `--version` 显示 `Graphwar II 0.1.0`，游戏版本请看主菜单右下角。`--logger-port` 设置调试日志首选端口。复原端未启用自动上传崩溃报告，详见[日志实测](../docs/06-verification.md#95-调试日志和线程本地槽)。

## 常见问题

- **选择了不匹配的包**　确认选择的是原版 2.0.60 游戏文件。源码 ZIP、安装向导和单独的 DLL 都不能作为资源包。下次使用 `--select` 重选。
- **已有 Rust 但提示缺链接器**　Windows 下运行 `build.cmd --portable`，改用独立的 GNU 工具链。此选项也适用于装了 Rust 但缺少 MSVC 构建工具的机器。
- **下载失败**　先看[失败站点和备用方案](#网络慢或下载失败)。`--offline` 仅使用现有下载和 Cargo 缓存。`--build-only` 完成检查后退出，便于阅读终端输出。
- **指定本地工具**　`GW2_PYTHON` 可指向 Python 可执行文件，`GODOT` 可指向 Godot 4.7.2 stable，`GW2_PCK` 可指向游戏包。也可在每次构建或启动时传 `--godot 路径`。
- **Global 列表为空**　进入 Battle 时，桌面端会从 `https://graphwar.com/graphwar_II_ip.txt` 读取目录地址。请确认网络允许访问该网址和它返回的 TCP 地址，再退出大厅重新进入。`GW2_BROKER_ADDR` 可以指定目录服务器的 `IP:端口`，请勿填入游戏房间的地址。只玩本地时可在启动前设为 `off`。构建参数 `--offline` 仅限制构建期间的下载。
- **曲线边缘有锯齿**　桌面默认使用 Godot 的桌面渲染器。Linux 上若看到 `switching to OpenGL 3` 和 `2D MSAA is not yet supported for GLES3`，请在反馈里附上显卡和渲染器日志。详见[实帧对比](../docs/16-client.md)。
- **导入或启动检查失败**　查看仓库根目录下的 `.gw2-build/import.log` 和 `.gw2-build/smoke.log`。反馈时请附上系统、所选包类型和首条报错，无需分享游戏文件。
- **清理**　退出客户端后移除 `.gw2-build/` 即可清除本地试玩工程、独立工具和构建缓存。玩家设置与回放位于 Godot 的用户数据目录，独立于该文件夹。

## 开发者

`.gw2-build/client/` 是独立生成的试玩工程。仓库中的 `client/` 保留开发场景和测试入口。场景及控件脚本来自 `recovered-src/`，界面与对局控制器在 Rust 中。运行 `bash client/run.sh assets --pck /path/to/Graphwar.pck` 可以单独准备开发目录的图形、字体和音频。开发编译、扩展部署与自检见[构建文档](../docs/18-build.md)，资源校验口径见[资源文档](../docs/17-resources.md)。
