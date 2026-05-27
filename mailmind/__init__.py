"""MailMind - AI 邮件智能助手"""

__version__ = "0.4.0"

from mailmind.agent import Agent
from mailmind.llm import LLM
from mailmind.config import Config
from mailmind.tools import ALL_TOOLS

__all__ = ["Agent", "LLM", "Config", "ALL_TOOLS", "__version__"]
