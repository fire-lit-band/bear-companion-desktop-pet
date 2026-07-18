# 小熊虫桌宠

一款适用于 Windows 的透明动画桌宠。

![全部动作总览](qa/全部桌宠动作分类总览.png)

## 功能

- 点击增加陪伴值，并随机播放开心动画；相邻两次不会重复。
- 按住拖动时，小熊虫会按照移动方向抱着元宝跑动。
- 平时在玩手机和趴着休息之间轮换主待机动作，并偶尔播放一次变身动画。
- 30 分钟未互动后出现委屈表情，2 小时后出现生气表情，6 小时后出现哭泣表情。
- 自动保存陪伴值、最后互动时间和桌面位置。
- 右键菜单可以查看状态、预览心情、调整桌宠大小、回到屏幕右下角或退出。

## 下载与安装

请在仓库的 **Releases** 页面下载安装版或单文件版：

- `BearCompanion-Setup-v1.0.0.exe`：安装版；
- `BearCompanion-Portable-v1.0.0.exe`：无需安装的单文件版。

安装版仅写入当前用户目录，不需要管理员权限，并提供：

- 开始菜单入口；
- 可选桌面快捷方式；
- Windows“已安装的应用”卸载入口；
- 卸载时选择保留或删除陪伴记录。

程序目前没有数字签名。Windows 首次运行时可能显示保护提示，请在确认文件来源后选择“更多信息 → 仍要运行”。

## 从源码运行

开发环境使用 Python 3.14 和 Pillow 12.1.1：

```powershell
python -m venv .venv-build
.\.venv-build\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv-build\Scripts\python.exe pet_app.py
```

运行检查：

```powershell
.\.venv-build\Scripts\python.exe -m unittest discover -s tests -v
.\.venv-build\Scripts\python.exe validate_assets.py
```

构建独立程序：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

构建安装包前，需要先生成文件夹版和单文件版，再运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\installer\build_installer.ps1
```

## 素材与兼容性

- 包含 30 个透明 GIF 动画。
- 支持 Windows 10/11 64 位。
- 表情包素材取自 ACHI 的“小熊虫”系列，请仅在获得相应授权的范围内使用与分发。
