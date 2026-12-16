"""Every MCP tool in the order tools/list shows them: the read tools first, then the write tools
(a read-only connection lists the read ones only). docs/MCP.md §5."""

from app.modules.mcp.calendar_tools import CALENDAR_TOOLS
from app.modules.mcp.db_tools import DB_TOOLS
from app.modules.mcp.doc_tools import DOC_TOOLS
from app.modules.mcp.drive_tools import DRIVE_TOOLS
from app.modules.mcp.reminder_tools import REMINDER_TOOLS
from app.modules.mcp.task_tools import TASK_TOOLS
from app.modules.mcp.tools import MESSAGE_TOOLS, Tool

# The families in order: conversations (M195), tasks and deadlines (M198), then (M199) the
# calendar, reminders, canvases and pages, (M247) the pages' databases, and the drive.
FAMILIES: tuple[tuple[Tool, ...], ...] = (
    MESSAGE_TOOLS,
    TASK_TOOLS,
    CALENDAR_TOOLS,
    REMINDER_TOOLS,
    DOC_TOOLS,
    DB_TOOLS,
    DRIVE_TOOLS,
)
TOOLS: tuple[Tool, ...] = (
    *(t for family in FAMILIES for t in family if not t.write),
    *(t for family in FAMILIES for t in family if t.write),
)
TOOLS_BY_NAME = {tool.name: tool for tool in TOOLS}
