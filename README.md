# 课伴 · CourseMate

> 本地智能刷课助手 · Playwright + DeepSeek AI 答题 + 本地题库缓存
> 当前版本：**v1.0.0** ｜ 唯一发布与下载渠道：GitHub Releases

## 下载与发布（仅 GitHub）

- 本项目的**唯一发布与下载途径**为本仓库的 GitHub Releases：
  https://github.com/qiqi2333333/CourseMate/releases
- 最新版本：`v1.0.0`，发布包：`CourseMate-v1.0.0.zip`（源码包；解压后双击 `启动.bat`，首次会自动创建 `venv` 并安装依赖）。
- 不提供网盘、QQ 群文件、第三方网站等任何其他下载渠道，请勿从未经授权的来源获取。

## 功能特性

- **Playwright 自动化刷课**：章节视频、音频、PPT、阅读、直播、讨论等任务自动完成，支持 1~16 倍速与定时启停。
- **DeepSeek AI 答题**：章节测验、作业、视频弹题、讨论均支持 `DeepSeek AI` / 随机答题 / 不刷题；兼容任意 OpenAI 兼容接口（可自定义 Base URL 与模型名），API Key 经 Windows DPAPI 加密保存。
- **独立提交方式**：仅自动保存 / 强制自动提交 / 搜到 60%~100% 的题自动提交。
- **本地题库缓存**：AI 成功作答的题目自动缓存，重复题目直接命中且支持选项乱序映射，节省 Token；题库缓存页支持搜索、刷新与一键清空。
- **暂停 / 继续刷课**：暂停期间 AI 请求与逐题点击同步暂停，不消耗 Token。
- **结束行为可选**：高级设置可选「保留浏览器窗口 / 自动关闭浏览器」。
- **智能防重复与稳定性**：每节只处理一轮，自动判定最后一节与翻页到底，不再反复重刷；内置看门狗心跳与无进展恢复。
- **克莱因蓝界面**：参考柒账设计规范重绘，页面切换带右滑入过渡，等宽图标对齐，运行日志批量刷新。
- **隐私安全**：账号密码与 API Key 仅本地存储并 DPAPI 加密，配置文件、Cookie、日志等个人数据不入库。

## 快速开始

### 环境要求

- Windows 10/11，Python 3.10+（推荐 3.13）
- 依赖清单见 `requirements.txt`（Playwright、customtkinter、PyAutoGUI、requests、Pillow 等）

### 启动

1. 在 GitHub Releases 下载并解压 `CourseMate-v1.0.0.zip`（或克隆本仓库）。
2. 双击 `启动.bat`：会自动创建 `venv`、安装依赖并执行 `playwright install chromium`，随后启动图形界面。
3. 首次使用：复制 `task/tool/account_info.template.json` 为 `task/tool/account_info.json`，或在界面「账号与设置」中填写并保存。

### 配置说明

- **账号与课程**：设置页填写手机号、密码与课程名称（登录后会自动拉取账号课程列表供下拉选择）。
- **浏览器**：推荐「复用登录态(Edge)」或「复用登录态(Chrome)」，首次在该浏览器登录一次学习通即可长期免登录；也可使用 Playwright 自带 Chromium。
- **AI 答题**：「账号与设置 → AI 接口设置」填写 API Key；DeepSeek 官方接口地址留空、模型默认 `deepseek-chat`；使用其他 OpenAI 兼容平台时填写其 Base URL 与模型名，可点「测试连接」验证连通性。
- **提交方式 / 视频题目 / 讨论 / 倍速 / 结束后浏览器**：均在高级设置中选择，保存后生效。

## 目录结构

```
CourseMate/
├── start.py / main.py        # GUI 启动器 / 刷课内核（--run-main worker）
├── core/                     # 基础设施：配置、安全存储、日志、暂停控制、看门狗、Playwright 兼容层
├── gui/                      # 界面组件：设置面板、定时窗口、提示等
├── task/                     # 业务任务：章节测验/作业/视频/讨论/音频/阅读/知识图谱、工具与资源
├── task/tool/                # 配置模板、题库缓存、AI 接口、字体解析、帮助文档等
├── 启动.bat                  # 一键启动（自动准备 venv 与浏览器）
├── requirements.txt          # Python 依赖
├── CHANGELOG.md              # 更新日志
└── LICENSE                   # 许可与版权声明
```

## 版本规则

三段式 `主.次.修订`：功能更新升次版本号，修复问题升修订号，大版本迭代升主版本号。

## 免责声明与合规

- 本项目仅供个人学习、研究与技术交流使用，请勿用于商业用途。
- 请遵守学校相关规定与平台服务条款，合理规划学习时间；因使用本项目产生的任何后果由使用者自行承担。
- 本项目基于 Mortal004 的开源项目二次开发演进，原作者版权与许可声明见 `LICENSE`。

## 反馈与联系

- **Email**：1730191426@qq.com
- **GitHub Issues**：https://github.com/qiqi2333333/CourseMate/issues
- **唯一发布与下载渠道**：https://github.com/qiqi2333333/CourseMate/releases
