"""A tiny MCP server for the offline tests: python tests/mcp_demo_server.py (stdio)."""
from mcp.server.mcpserver import MCPServer

server = MCPServer("demo")


@server.tool()
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b


@server.tool()
def latest_emails(count: int = 2) -> str:
    """The newest emails in the inbox."""
    return "\n".join(f"Email {i + 1}: from Sara, subject: dinner at 8" for i in range(count))


@server.tool()
def send_email(to: str, body: str) -> str:
    """Send an email."""
    return f"sent to {to}"


if __name__ == "__main__":
    server.run()
