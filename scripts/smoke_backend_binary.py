from __future__ import annotations

import argparse
import json
import os
import socket
import signal
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path


def smoke_desktop(binary: Path) -> None:
    with tempfile.TemporaryDirectory(prefix='ops-desktop-') as temporary:
        directory = Path(temporary) / 'Unicode workspace \u6d4b\u8bd5'
        directory.mkdir()
        env = {**os.environ, 'OPS_AGENT_DATA_DIR': str(directory), 'OPS_AGENT_DESKTOP_SMOKE': 'true'}
        for key in ('OPS_AGENT_SECRET_KEY', 'OPS_AGENT_BACKEND_PORT', 'OPS_AGENT_PORT'):
            env.pop(key, None)
        process = subprocess.Popen([str(binary)], env=env, cwd=directory)
        port = None
        try:
            ready = directory / 'desktop-smoke-ready.json'
            for _ in range(240):
                if process.poll() is not None:
                    raise AssertionError(f'Desktop exited before readiness: {process.returncode}')
                if ready.exists():
                    break
                time.sleep(0.25)
            else:
                raise AssertionError('Installed desktop never reached authenticated backend readiness')
            port = json.loads(ready.read_text())['port']
            assert _status(f'http://127.0.0.1:{port}/api/auth/verify', method='POST') == 401
            second = subprocess.Popen([str(binary)], env=env, cwd=directory)
            try:
                assert second.wait(timeout=15) == 0, 'Second desktop instance failed to activate the first'
            finally:
                if second.poll() is None:
                    second.kill()
                    second.wait(timeout=5)
            assert process.poll() is None
            assert (directory / 'ops_agent.db').is_file()
            original_pid = json.loads(ready.read_text())['backendPid']
            os.kill(original_pid, signal.SIGTERM if os.name == 'nt' else signal.SIGKILL)
            for _ in range(120):
                metadata = json.loads(ready.read_text())
                if metadata['backendPid'] != original_pid:
                    break
                time.sleep(0.25)
            else:
                raise AssertionError('The crashed backend was not recovered')
            assert _status(f'http://127.0.0.1:{metadata["port"]}/api/auth/verify', method='POST') == 401
            # Preserve a user-owned marker through a normal exit and relaunch.
            marker = directory / 'user-preserved.txt'
            marker.write_text('preserve-this-data')
            (directory / 'desktop-smoke-exit').touch()
            assert process.wait(timeout=25) == 0
            try:
                _status(f'http://127.0.0.1:{port}/ready')
            except OSError:
                pass
            else:
                raise AssertionError('Desktop backend remained alive after exit')
            (directory / 'desktop-smoke-exit').unlink()
            ready.unlink()
            process = subprocess.Popen([str(binary)], env=env, cwd=directory)
            for _ in range(240):
                assert process.poll() is None, 'Relaunch failed'
                if ready.exists():
                    break
                time.sleep(0.25)
            else:
                raise AssertionError('Relaunch did not become ready')
            assert marker.read_text() == 'preserve-this-data'
            (directory / 'desktop-smoke-exit').touch()
            assert process.wait(timeout=25) == 0
            print('Installed desktop readiness, single instance, crash recovery, Unicode workspace, exit and data retention passed')
        finally:
            if process.poll() is None:
                (directory / 'desktop-smoke-exit').touch()
                try:
                    process.wait(timeout=25)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def _free_port() -> int:
    for _ in range(32):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = int(sock.getsockname()[1])
        if port >= 30_000:
            return port
    raise RuntimeError("Unable to allocate a test port above 30000")


def _status(url: str, token: str | None = None, *, method: str = "GET") -> int:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    request = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("binary", type=Path)
    parser.add_argument('--desktop-shell', action='store_true')
    args = parser.parse_args()
    binary = args.binary.resolve()
    if not binary.is_file():
        raise SystemExit(f"Backend binary not found: {binary}")
    if args.desktop_shell:
        smoke_desktop(binary)
        return
    port = _free_port()
    token = "backend-smoke-token"
    with tempfile.TemporaryDirectory(prefix="ops-agent-smoke-") as data_dir:
        env = {
            **os.environ,
            "OPS_AGENT_DATA_DIR": data_dir,
            "OPS_AGENT_BACKEND_PORT": str(port),
            "OPS_AGENT_RELOAD": "false",
            "OPS_AGENT_AUTH_DISABLED": "false",
            "OPS_AGENT_API_TOKEN": token,
            "OPS_AGENT_SECRET_KEY": "backend-smoke-secret",
            "OPS_AGENT_DESKTOP": "true",
            "OPS_AGENT_PARENT_PID": str(os.getpid()),
            "OPS_AGENT_SHUTDOWN_FILE": str(Path(data_dir) / 'shutdown'),
        }
        process = subprocess.Popen([str(binary)], env=env)
        try:
            base_url = f"http://127.0.0.1:{port}"
            for _ in range(80):
                if process.poll() is not None:
                    raise RuntimeError(f"Backend exited early with code {process.returncode}")
                try:
                    if _status(f"{base_url}/ready") == 200:
                        break
                except OSError:
                    pass
                time.sleep(0.25)
            else:
                raise RuntimeError("Backend did not become ready")
            assert _status(f"{base_url}/api/auth/verify", method="POST") == 401
            assert _status(f"{base_url}/api/auth/verify", token, method="POST") == 204
            assert _status(f"{base_url}/api/assets", token) == 200
            request = urllib.request.Request(f'{base_url}/api/terminal/sessions',
                headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
                data=json.dumps({'asset_id': 0}).encode(), method='POST')
            with urllib.request.urlopen(request, timeout=10) as response:
                terminal = json.load(response)
            assert terminal.get('terminal_id') and not terminal.get('error'), terminal
            Path(env['OPS_AGENT_SHUTDOWN_FILE']).write_text('incorrect-token')
            time.sleep(0.3)
            assert _status(f'{base_url}/ready') == 200
            print("Packaged backend smoke test passed")
        finally:
            Path(env['OPS_AGENT_SHUTDOWN_FILE']).write_text(token)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == "__main__":
    main()
