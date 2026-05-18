"""MailMind - AI 邮件智能助手，基于 CoreCoder 架构改造。"""

__version__ = "0.4.0"

from corecoder.agent import Agent
from corecoder.llm import LLM
from corecoder.config import Config
from corecoder.tools import ALL_TOOLS

__all__ = ["Agent", "LLM", "Config", "ALL_TOOLS", "__version__"]
