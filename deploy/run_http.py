"""Run the upstream stdio MCP over local-only Streamable HTTP.

This intentionally binds to loopback: the upstream server has no auth.
"""

import logging
import os
import sqlite3
import threading
from xuexitong_mcp.chapter_resources import _CACHE_DIR, _prune_expired_cache
from xuexitong_mcp.resource_cache import prune_index
from xuexitong_mcp.server import mcp

mcp.settings.host = '127.0.0.1'
mcp.settings.port = int(os.environ.get('XXT_MCP_PORT', '18740'))


def _cache_maintenance() -> None:
    """启动时及每小时清理超过 72 小时没有访问的课件临时缓存。"""
    while True:
        try:
            _CACHE_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
            _prune_expired_cache(_CACHE_DIR)
            prune_index()
        except (OSError, sqlite3.Error):
            logging.exception("xuexitong_cache_maintenance_failed")
        threading.Event().wait(3600)


if __name__ == '__main__':
    threading.Thread(target=_cache_maintenance, name='xxt-cache-janitor',
                     daemon=True).start()
    mcp.run(transport='streamable-http')
