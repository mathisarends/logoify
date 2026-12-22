try:
    from .server import create_server, main
except ModuleNotFoundError as exc:
    if exc.name != "fastmcp":
        raise
    raise ImportError(
        'Install the MCP server with pip install "logoify[mcp]".', name=exc.name
    ) from exc

__all__ = ["create_server", "main"]
