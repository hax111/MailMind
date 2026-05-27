# MailMind — AI 邮件智能助手

<p align="center">
  <strong>让 AI 帮你管理邮箱 — 收发、智能回复、摘要、分类、待办提取，一站搞定</strong>
</p>

---

## ✨ 功能特性

- **📧 邮件收发** — 读取收件箱、发送邮件、智能回复，支持 HTML 邮件
- **🔍 邮件搜索** — 按关键词、发件人、日期等多维度搜索邮件
- **📋 智能摘要** — 自动总结邮件内容，快速了解要点
- **🗂️ 文件夹浏览** — 列出邮箱文件夹，自由切换查看
- **📎 附件管理** — 下载/阅读附件，支持 PDF、Word 等文档智能解析
- **✅ 待办提取** — 从邮件中自动识别待办事项，支持定时扫描与提醒
- **🧠 上下文压缩** — 三层渐进式压缩策略，长对话不溢出
- **🔄 会话管理** — 保存/恢复对话，中断后可继续
- **📖 犯错日志** — 自动记录错误经验，越用越聪明
- **🔌 多模型支持** — 兼容任何 OpenAI API 格式的 LLM（OpenAI、DeepSeek、Qwen、Ollama 等）

## 📷 效果展示

### 启动欢迎

启动 MailMind 后，AI 助手会热情地问候你，并简要介绍自己的能力。

<p align="center">
  <img src="assets/screenshot-01-startup.png" alt="MailMind 启动界面" width="700">
</p>

### 收件箱浏览

输入自然语言即可查看邮件列表，AI 会自动调用邮箱工具并以清晰的表格格式展示结果。

<p align="center">
  <img src="assets/screenshot-02-inbox.png" alt="收件箱浏览" width="700">
</p>

### 查看邮件详情

指定邮件编号或关键词，AI 会完整展示邮件内容，包括发件人、时间、正文等关键信息。

<p align="center">
  <img src="assets/screenshot-03-email-detail.png" alt="邮件详情查看" width="700">
</p>

### 智能摘要

面对长邮件时，让 AI 自动提炼要点，几秒钟就能掌握核心内容。

<p align="center">
  <img src="assets/screenshot-04-summary.png" alt="智能摘要" width="700">
</p>

### 智能回复

AI 根据邮件内容草拟回复，并在发送前向你展示预览，确认后才真正发出。

<p align="center">
  <img src="assets/screenshot-05-reply-confirm.png" alt="智能回复与发送确认" width="700">
</p>

### 待办事项提取

支持自然语言或 `/todo scan` 指令触发，AI 自动扫描收件箱并从邮件中识别待办任务，整理成清晰的任务清单。

<p align="center">
  <img src="assets/screenshot-06-todo.png" alt="待办事项提取" width="700">
</p>

## 🚀 快速开始

### 安装

```bash
# 使用 uv（推荐）
uv sync

# 或使用 pip
pip install -e .
```

### 配置环境变量

**方式一：使用 .env 文件（推荐）**

```bash
# 复制配置模板
cp .env.example .env

# 编辑 .env 文件，填入你的 API Key 和邮箱配置
# 注意：.env 文件已被加入 .gitignore，不会被提交到 Git
```

**方式二：导出环境变量**

```bash
# === LLM 配置（必填） ===
export OPENAI_API_KEY=sk-...          # OpenAI / DeepSeek / 其他兼容 API

# === 邮箱配置（必填） ===
export EMAIL_ACCOUNT=your@qq.com      # QQ 邮箱账号
export EMAIL_AUTH_CODE=xxxxxxxxxxxx   # QQ 邮箱授权码（非密码）

# === 可选配置 ===
export OPENAI_BASE_URL=https://api.deepseek.com  # 自定义 API 地址
export MAILMIND_MODEL=deepseek-chat               # 模型名称（默认 gpt-4o）
export MAILMIND_MAX_TOKENS=4096                    # 最大输出 token
export MAILMIND_TEMPERATURE=0                      # 温度参数
```

**配置项说明**

| 变量 | 必填 | 说明 |
|------|------|------|
| `OPENAI_API_KEY` | ✅ | OpenAI 兼容 API 密钥 |
| `OPENAI_BASE_URL` | ❌ | API 基础地址（默认 `https://api.openai.com/v1`） |
| `MAILMIND_MODEL` | ❌ | 模型名称（默认 `gpt-4o`） |
| `EMAIL_ACCOUNT` | ✅ | QQ 邮箱账号 |
| `EMAIL_AUTH_CODE` | ✅ | QQ 邮箱授权码（非登录密码） |

> **QQ 邮箱授权码获取**：登录 QQ 邮箱 → 设置 → 账户 → POP3/IMAP/SMTP 服务 → 开启并生成授权码

### 启动

```bash
# 交互模式
mailmind

# 单次提问模式
mailmind -p "帮我查看最近的邮件"

# 指定模型
mailmind -m deepseek-chat

# 恢复上次会话
mailmind -r <session-id>
```

## 🛠️ 工具列表

MailMind 内置以下工具，AI 会根据你的指令自动调用：

| 工具 | 说明 |
|------|------|
| `read_inbox` | 读取收件箱邮件 |
| `send_email` | 发送邮件 |
| `reply_email` | 回复邮件 |
| `search_email` | 搜索邮件 |
| `list_folders` | 列出邮箱文件夹 |
| `download_attachment` | 下载附件 |
| `read_attachment` | 读取附件内容 |
| `analyze_attachment` | 智能分析附件（PDF/Word 等） |
| `todo` | 待办事项管理（添加/完成/扫描） |
| `read_file` | 读取本地文件 |
| `write_file` | 写入文件 |
| `edit_file` | 编辑文件 |
| `glob` | 文件搜索 |
| `grep` | 内容搜索 |
| `bash` | 执行 Shell 命令 |

## ⌨️ 内置命令

在交互模式中，输入以下斜杠命令：

| 命令 | 说明 |
|------|------|
| `/help` | 显示帮助 |
| `/reset` | 清空对话历史 |
| `/model` | 查看/切换当前模型 |
| `/tokens` | 显示 token 用量与费用估算 |
| `/compact` | 手动压缩上下文 |
| `/diff` | 显示本次会话修改的文件 |
| `/save` | 保存当前会话 |
| `/sessions` | 列出已保存的会话 |
| `/todo` | 查看待办任务 |
| `/todo scan` | 扫描邮件提取新待办 |
| `/lessons` | 查看犯错日志 |
| `/learn <规则>` | 添加新规则到犯错日志 |
| `quit` | 退出 |

> **输入技巧**：`Enter` 发送消息，`Esc + Enter` 插入换行

## 🏗️ 架构设计

### 三层渐进式提示架构

```
Layer 0: 核心身份（始终加载）
  └── 角色定义、环境信息、工具列表、安全红线、通用准则

Layer 1: 领域规则（按需注入）
  └── 当首次调用某领域工具时，自动注入对应规则
      ├── email_rules — 邮件操作规范
      ├── file_rules  — 文件操作规范
      └── todo_rules  — 待办管理规范

Layer 2: 犯错日志（运行时积累）
  └── 基于历史错误自动总结的规则，越用越准
```

### 三层上下文压缩

```
50% 容量 → Layer 1: 截断旧的工具输出（保留首尾行）
70% 容量 → Layer 2: LLM 摘要旧对话（保留最近 8 轮）
90% 容量 → Layer 3: 紧急压缩（仅保留摘要 + 最近 4 条）
```

### 核心循环

```
用户消息 → LLM（含工具定义）→ 有工具调用？
  ├── 是 → 执行工具（支持并行）→ 回到 LLM
  └── 否 → 返回文本回复给用户
```

## 📁 项目结构

```
mailmind/
├── __init__.py          # 包入口
├── __main__.py          # python -m mailmind 入口
├── agent.py             # 核心 Agent 循环
├── cli.py               # 交互式 REPL 界面
├── config.py            # 配置管理（环境变量 + 密钥环）
├── llm.py               # LLM 接口（OpenAI / LiteLLM）
├── prompt.py            # 系统提示词（三层架构）
├── context.py           # 上下文压缩管理
├── session.py           # 会话保存/恢复
├── lessons.py           # 犯错日志管理
├── email_display.py     # 邮件展示格式化
├── knowledge/           # 领域规则
│   ├── email_rules.py
│   ├── file_rules.py
│   └── todo_rules.py
├── tools/               # 工具实现
│   ├── read_inbox.py
│   ├── send_email.py
│   ├── reply_email.py
│   ├── search_email.py
│   ├── list_folders.py
│   ├── download_attachment.py
│   ├── read_attachment.py
│   ├── analyze_attachment.py
│   ├── todo.py
│   ├── email_connection.py
│   ├── email_connection_pool.py
│   └── ...
└── todo/                # 待办存储
    └── store.py
```

## 🔌 支持的 LLM 提供商

| 提供商 | 配置方式 |
|--------|----------|
| **OpenAI** | `export OPENAI_API_KEY=sk-...` |
| **DeepSeek** | `export OPENAI_API_KEY=sk-... OPENAI_BASE_URL=https://api.deepseek.com` |
| **Qwen（通义千问）** | `export OPENAI_API_KEY=sk-... OPENAI_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1` |
| **Ollama（本地）** | `export OPENAI_API_KEY=ollama OPENAI_BASE_URL=http://localhost:11434/v1 MAILMIND_MODEL=qwen2.5` |
| **其他 OpenAI 兼容** | 设置 `OPENAI_BASE_URL` 即可 |
| **100+ 提供商（LiteLLM）** | `pip install mailmind[litellm]` + `export MAILMIND_PROVIDER=litellm` |

## 🔒 安全设计

- **发送前确认** — 任何邮件发送前必须向用户展示预览并获得确认
- **绝不自动发送** — 未获确认不会调用 send_email / reply_email
- **附件安全** — 下载附件前自动分析风险并展示预览
- **密钥环集成** — 邮箱授权码优先从系统密钥环读取，避免明文存储

## 🧪 测试

```bash
pytest tests/
```

## 📜 许可证

[MIT License](LICENSE)

## 🙏 致谢

本项目基于 [CoreCoder](https://github.com/he-yufeng/CoreCoder) 架构改造而来，感谢原作者的优秀工作。
