try:
    from .server import create_server, main
except ModuleNotFoundError as exc:
    raise ImportError("The MCP server needs the extra logoify[mcp]") from exc

__all__ = ["create_server", "main"]
