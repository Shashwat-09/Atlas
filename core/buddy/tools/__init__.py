"""Importing this package registers every tool."""

from . import registry  # noqa: F401
from . import apps, browser, data, dev, events, files, input as input_tools, power, shell, spotify, system, windows  # noqa: F401
from . import screen  # noqa: F401
from . import appsearch  # noqa: F401  (Settings pages and searching inside apps)
from . import research  # noqa: F401  (web answers with sources)
from . import ui  # noqa: F401  (Atlas's own windows: the chat window)

from .registry import TOOLS, ToolError, openai_tools, run_tool  # noqa: F401
