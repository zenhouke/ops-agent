"""Cooperative shutdown and orphan detection for a desktop-owned backend."""
import asyncio
import os
from pathlib import Path


def parent_alive(pid: int) -> bool:
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x100000, False, pid)
        if not handle:
            return False
        try:
            return kernel.WaitForSingleObject(handle, 0) == 258
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


async def watch_desktop(server) -> None:
    path = os.getenv('OPS_AGENT_SHUTDOWN_FILE')
    parent = int(os.getenv('OPS_AGENT_PARENT_PID', '0'))
    token = os.getenv('OPS_AGENT_API_TOKEN', '')
    while not server.should_exit:
        requested = False
        if path and token:
            try:
                requested = Path(path).read_text() == token
            except FileNotFoundError:
                pass
        if requested or parent and not parent_alive(parent):
            server.should_exit = True
            return
        await asyncio.sleep(0.25)


async def serve_desktop(config) -> None:
    import uvicorn
    server = uvicorn.Server(config)
    watcher = asyncio.create_task(watch_desktop(server))
    try:
        await server.serve()
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
