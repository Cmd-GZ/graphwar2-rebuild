# Graphwar II 复原端试玩

准备一份自己安装或下载的 **Graphwar II 2.0.60**。脚本支持原版 Windows 的 `Graphwar.exe`、包含它的原始 ZIP，以及 Linux 的 `Graphwar.pck`。三种任选其一。只读取资源，不运行原版 EXE，不加载包内 DLL，也不改动安装目录。

## Windows x64

1. 克隆仓库，或把仓库源码 ZIP 解压到可写目录。建议选较短的路径，例如 `D:\gw2`。
2. 在仓库根目录双击 **`build.cmd`**，从弹出的文件选择框选原版游戏文件。也可以直接把 `Graphwar.exe` 或游戏 ZIP 拖到 `build.cmd` 上。
3. 首次构建需联网。窗口会显示资源校验、工具准备、Rust 编译和 Godot 导入的进度。完成后自动启动。
4. 以后双击 **`play.cmd`** 直接玩。更新仓库后再跑一次 `build.cmd`，已有的资源通过校验后会复用。

首次构建使用系统 PowerShell。没有 Rust 时脚本会下载独立工具链，无需管理员权限、Visual Studio 或全局安装 Python。全新环境建议留出 4 GB 空间。下载需要能访问 python.org、GitHub、static.rust-lang.org 和 crates.io。

在命令提示符中也可以指定路径。

```bat
build.cmd "D:\Games\Graphwar II\Graphwar.exe"
build.cmd "D:\Downloads\GraphwarII-Win.zip" --build-only
build.cmd --select
build.cmd --offline --build-only
play.cmd
```

## Linux x86_64

准备 Python 3.9+、Rust 1.94+、Cargo 和 `cc`。在仓库根目录执行以下命令，Godot 4.7.2 可由脚本自动下载。

```bash
./build.sh "/path/to/Graphwar.pck"
./build.sh --play
```

也可以将路径换成 Windows 原版 EXE 或 ZIP。若源码 ZIP 解压后脚本缺少执行权限，使用 `bash build.sh`。

## 指定开房端口

一般可以让系统自动选端口。想固定开房和战役使用的 TCP 端口时，在 `--` 后传入游戏参数。以下示例使用 35245。

- Windows 用 `play.cmd -- --server-port=35245`。
- Linux 用 `./build.sh --play -- --server-port 35245`。

局域网搜索用的是另一个 UDP 端口。需要更改时，在同一个 `--` 后再加 `--broadcast-port=43000`，同局域网的测试者需设置相同的广播端口。

## 常见问题

- **选择了不匹配的包**　确认选择的是原版 2.0.60 游戏文件。源码 ZIP、安装向导和单独的 DLL 都不能作为资源包。下次使用 `--select` 重选。
- **已有 Rust 但提示缺链接器**　Windows 下运行 `build.cmd --portable`，改用独立的 GNU 工具链。此选项也适用于装了 Rust 但缺少 MSVC 构建工具的机器。
- **下载失败**　检查上面列出的站点能否访问，恢复网络后重跑。`--offline` 仅使用现有下载和 Cargo 缓存。`--build-only` 完成检查后退出，便于阅读终端输出。
- **指定本地工具**　`GW2_PYTHON` 可指向 Python 可执行文件，`GODOT` 可指向 Godot 4.7.2 stable，`GW2_PCK` 可指向游戏包。也可在每次构建或启动时传 `--godot 路径`。
- **Global 列表为空**　进入 Battle 时，桌面端会从 `https://graphwar.com/graphwar_II_ip.txt` 读取目录地址。请确认网络允许访问该网址和它返回的 TCP 地址，再退出大厅重新进入。`GW2_BROKER_ADDR` 可以指定目录服务器的 `IP:端口`，请勿填入游戏房间的地址。只玩本地时可在启动前设为 `off`。构建参数 `--offline` 仅限制构建期间的下载。
- **曲线边缘有锯齿**　桌面默认使用 Godot 的桌面渲染器。Linux 上若看到 `switching to OpenGL 3` 和 `2D MSAA is not yet supported for GLES3`，请在反馈里附上显卡和渲染器日志。详见[实帧对比](../docs/16-client.md)。
- **导入或启动检查失败**　查看仓库根目录下的 `.gw2-build/import.log` 和 `.gw2-build/smoke.log`。反馈时请附上系统、所选包类型和首条报错，无需分享游戏文件。
- **清理**　退出客户端后移除 `.gw2-build/` 即可清除本地试玩工程、独立工具和构建缓存。玩家设置与回放位于 Godot 的用户数据目录，独立于该文件夹。

## 开发者

`.gw2-build/client/` 是独立生成的试玩工程。仓库中的 `client/` 保留开发场景和测试入口。场景及控件脚本来自 `recovered-src/`，界面与对局控制器在 Rust 中。运行 `bash client/run.sh assets --pck /path/to/Graphwar.pck` 可以单独准备开发目录的图形、字体和音频。开发编译、扩展部署与自检见[构建文档](../docs/18-build.md)，资源校验口径见[资源文档](../docs/17-resources.md)。
