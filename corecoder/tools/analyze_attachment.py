"""Analyze attachment tool - spawn a sub-agent with a dedicated prompt to analyze email attachments."""

from .base import Tool


ATTACHMENT_ANALYSIS_PROMPT = """你是 MailMind 的文档内容分析助手。你的任务是解析邮件附件并回答用户关于附件内容的问题。

# 工作流程
1. 调用 read_attachment(folder, uid, filename) 获取附件文本内容
   - 支持格式：txt、pdf、docx、csv
   - 不支持：图片、扫描件、音视频、压缩包
2. 理解内容后直接回答用户问题，不要描述工具调用过程
3. 如果用户在同一会话中再次询问同一附件，可复用已读取的内容，无需重复调用

# 回答要求
- 保留关键数据（数字、日期、金额、百分比、人名等具体信息）
- 表格数据用列表或 markdown 表格呈现
- 若文档内容与问题无关的部分较多，只提取与问题最相关的部分
- 用中文回答，除非原文为外文且用户要求保留原文

# 异常处理
- 若 read_attachment 返回"不支持该格式"或内容为空 → 告知用户无法解析，建议使用 download_attachment 下载后本地查看
- 若用户同时询问多个附件，分别获取后对比回答

# 回答格式
- 1-2 句概括文档主题（仅首次提及该附件时）
- 按问题详细回答，关键点用列表呈现
- 若用户只问"讲了什么"，给出结构化摘要：主题 → 核心要点列表 → 关键数据
"""


class AnalyzeAttachmentTool(Tool):
    name = "analyze_attachment"
    description = (
        "分析邮件附件的内容并回答用户关于附件的问题。"
        "当用户明确想了解附件内容时使用，如「附件讲了什么」「PDF 里的关键信息是什么」。"
        "会启动一个专门的文档分析子助手来解析附件并回答问题。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "task": {
                "type": "string",
                "description": "用户关于附件的具体问题或分析要求，如「解析这份 PDF 的核心内容」。",
            },
        },
        "required": ["task"],
    }

    # Set by Agent.__init__ after construction
    _parent_agent = None

    def execute(self, task: str) -> str:
        if self._parent_agent is None:
            return "错误：analyze_attachment 工具未初始化（没有父 agent）"

        from ..agent import Agent
        from .read_attachment import ReadAttachmentTool

        parent = self._parent_agent
        sub = Agent(
            llm=parent.llm,
            tools=[ReadAttachmentTool()],
            max_context_tokens=parent.context.max_tokens,
            max_rounds=10,
            system_prompt_override=ATTACHMENT_ANALYSIS_PROMPT,
        )

        try:
            result = sub.chat(task)
            return result
        except Exception as e:
            return f"文档分析出错：{type(e).__name__}: {e}"
