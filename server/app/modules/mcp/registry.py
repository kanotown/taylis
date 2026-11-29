"""Every MCP tool in the order tools/list shows them: the read tools first, then the write tools
(a read-only connection lists the read ones only). docs/MCP.md §5."""

from app.modules.mcp.task_tools import TASK_TOOLS
from app.modules.mcp.tools import MESSAGE_TOOLS, Tool

TOOLS: tuple[Tool, ...] = (
    *(t for t in MESSAGE_TOOLS if not t.write),
    *(t for t in TASK_TOOLS if not t.write),
    *(t for t in MESSAGE_TOOLS if t.write),
    *(t for t in TASK_TOOLS if t.write),
)
TOOLS_BY_NAME = {tool.name: tool for tool in TOOLS}
