"""Stable data paths shared by desktop and standalone backends."""
import os
from pathlib import Path
import shutil
import threading
from tempfile import TemporaryDirectory

from app.shared.config import APP_DIR
_migration_lock = threading.Lock()


def storage_directory(environment: str, name: str) -> Path:
    configured = os.getenv(environment)
    if configured:
        return Path(configured).expanduser().resolve()
    destination = APP_DIR / name
    legacy = Path(os.getenv('OPS_AGENT_LEGACY_DATA_DIR', str(Path.cwd() / '.ops-agent'))) / name
    # Preserve old data without moving or overwriting either tree. Ambiguous stores
    # remain separate and require an explicit directory override from the operator.
    with _migration_lock:
        if os.getenv('OPS_AGENT_DESKTOP') == 'true' and not destination.exists() and legacy.is_dir() and legacy.resolve() != destination.resolve():
            if legacy.is_symlink() or any(path.is_symlink() for path in legacy.rglob('*')):
                raise ValueError('Legacy data contains symbolic links. Configure its directory explicitly before migration.')
            APP_DIR.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(prefix='.migration-', dir=APP_DIR) as temporary:
                staging = Path(temporary) / name
                shutil.copytree(legacy, staging)
                staging.replace(destination)
    return destination
