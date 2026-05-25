"""Tool registry."""

from .bash import BashTool
from .read import ReadFileTool
from .write import WriteFileTool
from .edit import EditFileTool
from .glob_tool import GlobTool
from .grep import GrepTool
from .agent import AgentTool
from .read_inbox import ReadInboxTool
from .send_email import SendEmailTool
from .reply_email import ReplyEmailTool
from .search_email import SearchEmailTool
from .download_attachment import DownloadAttachmentTool
from .list_folders import ListFoldersTool
from .read_attachment import ReadAttachmentTool
from .analyze_attachment import AnalyzeAttachmentTool
from .todo import TodoTool

ALL_TOOLS = [
    BashTool(),
    ReadFileTool(),
    WriteFileTool(),
    EditFileTool(),
    GlobTool(),
    GrepTool(),
    AgentTool(),
    # 邮件工具
    ListFoldersTool(),
    ReadInboxTool(),
    SendEmailTool(),
    ReplyEmailTool(),
    SearchEmailTool(),
    DownloadAttachmentTool(),
    ReadAttachmentTool(),
    AnalyzeAttachmentTool(),
    # 待办工具
    TodoTool(),
]


def get_tool(name: str):
    """Look up a tool by name."""
    for t in ALL_TOOLS:
        if t.name == name:
            return t
    return None
