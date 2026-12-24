<p align="center"><img src="site/fuguang.png" width="88" height="88" alt="浮光"></p>

# 浮光 · 人像工作室

在 Windows 本机分组整理、对齐和审查人像。每组的张数由你决定。选择照片后再选处理方式，点「确定」进入队列。每组完成后可以单独审查和下载，后续任务继续处理。

## 在当前电脑打开

双击桌面上的「浮光」。服务就绪后，也可以访问 [本机工作室](http://127.0.0.1:4025/)。处理设置与导出方法见[使用说明](使用说明.md)。

## 从源码重建启动器

本仓库保存工作室源码、图标和浏览器端定位资源。使用现有的 Windows 运行环境时，将项目和 `mirafans-five-view-lab` 放在同一个父目录下。工作室从后者加载 Python 运行环境、推理代码和模型。选择保存目录使用本机安装的 Python 3.14，具体路径见 `desk.py` 中的 `choose()`。

在安装了 .NET Framework 4.x 的 Windows 上，进入项目目录，在 PowerShell 执行以下命令。

```powershell
.\build.ps1
.\浮光.exe
```

构建脚本从 `assets/fuguang.png` 生成网页图标和 Windows 多尺寸图标，并编译启动器。独立的模型目录、系统运行环境和本机缓存不随 Git 仓库分发。浏览器端定位资源的许可见 [site/vision/LICENSE](site/vision/LICENSE)。

## 照片和密钥

照片、补全参考、队列、任务记录、启动日志和密钥只保存在本机，均不纳入版本控制。仅在你主动选择 Seedream 且检测到需要修补的区域时，工作室才会将相关照片发往火山方舟。已有成片的肤色校正在本机完成。
