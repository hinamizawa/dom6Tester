# Dom6Tester

Dom6Tester 从 Dominions 6 的 `.trn` 文件读取战报、侦察报告和己方部队, 在独立的测试局里比较布阵、科研和施法脚本. Web 界面和命令行共用同一个 `dom6arena` 包. 下载本仓库即可启动, 无需单独的 Web 压缩包或桌面程序.

## 在 Windows 上启动 Web 界面

1. 安装 Dominions 6 和 Python 3.10 或更新版本. 保留完整的 `dom6arena_standalone` 目录, 其中包含程序、数据、地图和测试用 Mod.
2. 双击 [Launch-Dom6Tester.cmd](dom6arena_standalone/Launch-Dom6Tester.cmd). 启动器会打开默认浏览器. 若浏览器未自动打开, 可复制终端显示的本机地址.
3. 在「路径设置」中选择存档目录、游戏程序和测试输出目录, 点击「应用」. 存档可选 `savedgames`、它的上级目录或具体的一局. 游戏程序可选 `Dominions6.exe` 或安装目录. 输出目录应与游戏安装目录、游戏数据和原存档分开.
4. 使用完毕后点击「退出」以停止本地服务. 服务仅监听 `127.0.0.1`, 启动地址含本次会话的随机令牌, 请勿分享.

在仓库根目录也可用 PowerShell 启动. 下例只打印本机地址, 适合手动选择浏览器.

```powershell
.\dom6arena_standalone\Launch-Dom6Tester.cmd --no-browser
```

在 `dom6arena_standalone` 目录下可直接使用 Python. `--game` 可选, 其参数是存档文件夹名.

```powershell
python -B -X utf8 -m dom6arena web --help
python -B -X utf8 -m dom6arena web --game MyGame
```

启动器支持通过 `DOM6_DESKTOP_PYTHON` 指定 Python 路径. 也保留了 [macOS 启动脚本](dom6arena_standalone/Launch-Dom6Tester.command). 这次集成在 Windows 上验证.

## 用地图配置战斗

1. 选择存档和玩家回合文件. 地图需要本机已有的 `.map` 和 v3 `.d6m` 文件. 可缩放、平移、切换地表与地下, 或输入省份编号定位. 国家归属和地形可分别着色.
2. 选择「我方」或「敌方」, 在地图上点选省份. 从当前部队、战报或侦察估计中选取来源. 战报可选择攻方或守方及战前或战后, 再点「加入我方」或「加入敌方」. 同一方可合并多个省份.
3. 检查双方国家和七系科研, 选择战场与进攻方. 有对应国家的同回合文件时可以预填科研. 点击「预览布阵」查看指挥官、小队和重叠位置. 侦察估计可能缺少坐标和准确数量.
4. 选择模式并点击「生成测试」. 源存档只读. 如有同回合 `.2h`, 程序会在原位置读取, 记录其哈希. 若命令发生变化, 重新载入后再测试.

| 模式 | 生成内容 |
| --- | --- |
| 战前存档 | 一份可以在游戏中继续调整的独立测试局. |
| 自动结算 | 一场完整战斗, 包括战后存档、战斗详情和日志. |
| 批量结算 | 1 到 500 场, 记录逐场胜负、双方损失、回放种子、战斗详情和压缩日志, 并显示汇总和曲线. |

批量模式默认「各胜方保留一场」, 每个胜方首次通过验证的战斗保留完整地图和存档. 其余行标为「仅战报」, 可查看详情和日志. 如果之后要挑选任意一场回放, 开跑前请选择「保留全部存档」. 只凭种子无法恢复舍弃的存档. 点击「在游戏中打开」会在独立副本中载入选定的测试局.

## 路径、输出和隐私

- 本机路径保存在 `dom6arena_standalone/desktop_settings.json`. 首次启动可用 `DOM6_SAVE`、`DOM6_DIR` 和 `DOM6_DESKTOP_OUTPUT` 设置默认值. 独立安装默认写入 `dom6arena_standalone/arena_runs/`. 在配有 `tools.local.json` 的 Dom6 工作区中, 程序还会读取本机路径, 默认写入工作区的 `build/Dom6Tester/arena_runs/`.
- 每批使用独立目录. `batch_results.json` 记录设置、源文件哈希、汇总及每场结果. `retained` 表示是否保留完整存档. 生成失败时请保留现场日志. 取消批次后, 已写入的结果仍可查阅.
- 试验目录含源回合快照、个人路径和其他私有数据. 请勿把整个试验目录上传或分享. 界面可使用[本地旗帜](dom6arena_standalone/dom6arena/desktop_web/flags/SOURCES.md)和自备的 `desktop_web/forest.jpg`. 没有图片时使用归属色和渐变背景.
- 在 Windows 上, 「选择目录」和「选择程序」按钮可调用 Python 自带的 Tk 文件选择器. 如果当前 Python 没有安装 Tk, 仍可直接输入或粘贴路径. Web 服务和命令行均可独立运行.

## 命令行与配置

在 `dom6arena_standalone` 目录中运行 `python -B -m dom6arena --help` 可查看命令列表. 例如, `python -B -m dom6arena nations --era 1` 列出早期国家. Web 界面自动生成独立的测试配置, 无需编辑 `arena_config.json`.

已有 JSON 脚本仍可通过 `python -B -m dom6arena.arena_build 配置文件路径` 调用构建器. 手动调用构建器前, 请确认 `DOM6_APPDATA` 指向独立的测试数据目录, 并检查源文件和测试局名称. 构建器会重建同名测试局. 请保留 `resources/pretender_placeholder.2h` 模板.

配置中的 `pretender` 可以指定伪神和魔法路径, `extra_units` 可以添加额外部队. 例如, 下列片段用于一方的配置, 实际数值需按场景调整.

```json
{
  "pretender": {"id": 1967, "magic_paths": {"F": 4, "S": 4}},
  "extra_units": [{"id": 3714, "count": 100, "as_commander": false}]
}
```

测试地图 `ww21duel` 的 1–4 号省为陆地, 5–7 号省为水域, 8–10 号省在地下. 手动设置出生点时请核对地形. 侦察报告只能估计兵种和数量, 对手的伪神和祝福信息也可能不完整. 复盘已有战斗时优先使用对应战报.
