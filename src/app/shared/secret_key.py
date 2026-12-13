import os
import secrets
import sys
import base64
import logging
import threading
from pathlib import Path
from app.utils.file_store import atomic_write_text
_desktop_key_lock = threading.RLock()


def _desktop_secret_key() -> str:
    with _desktop_key_lock:
        return _load_desktop_secret_key()


def _load_desktop_secret_key() -> str:
    data_dir = Path(os.environ["OPS_AGENT_DATA_DIR"])
    data_dir.mkdir(parents=True, exist_ok=True)
    key_path = data_dir / "secret.key"
    protected = data_dir / 'secret.protected'
    account_path = data_dir / 'secret-account'
    if sys.platform != 'win32':
        if not account_path.exists():
            atomic_write_text(account_path, secrets.token_hex(24))
        account = account_path.read_text().strip()
        if not account:
            raise ValueError('Desktop vault account identifier is empty')
    if sys.platform == 'win32':
        from app.shared.platform_secrets import windows_protect
        if protected.exists():
            return windows_protect(base64.b64decode(protected.read_text()), decrypt=True).decode()
        value = key_path.read_text().strip() if key_path.exists() else secrets.token_urlsafe(48)
        if not value:
            raise ValueError('Desktop encryption key is empty')
        atomic_write_text(protected, base64.b64encode(windows_protect(value.encode())).decode())
        # Verify before removing the legacy plaintext. Existing ciphertext keeps its key.
        if windows_protect(base64.b64decode(protected.read_text()), decrypt=True).decode() != value:
            raise ValueError('Desktop encryption key verification failed')
        key_path.unlink(missing_ok=True)
        return value
    if sys.platform == 'darwin':
        from app.shared.platform_secrets import mac_secret
        value = key_path.read_text().strip() if key_path.exists() else secrets.token_urlsafe(48)
        saved = mac_secret(account, value)
        if key_path.exists() and saved != value:
            raise ValueError('Keychain and legacy desktop key do not match')
        if mac_secret(account) != saved:
            raise ValueError('Keychain verification failed')
        key_path.unlink(missing_ok=True)
        return saved
    if sys.platform.startswith('linux'):
        from app.shared.platform_secrets import linux_secret
        marker = data_dir / 'secret-service'
        try:
            value = key_path.read_text().strip() if key_path.exists() else secrets.token_urlsafe(48)
            saved = linux_secret(account, None if marker.exists() else value)
            if key_path.exists() and saved != value:
                raise ValueError('Secret Service and legacy desktop key do not match')
            if linux_secret(account) != saved:
                raise ValueError('Secret Service verification failed')
            atomic_write_text(marker, 'Secret Service')
            key_path.unlink(missing_ok=True)
            return saved
        except OSError:
            if marker.exists():
                raise  # Never replace a key whose vault has become inaccessible.
            logging.getLogger(__name__).warning('Secret Service unavailable. Desktop key uses an owner-only local file.')
    if key_path.exists():
        secret_key = key_path.read_text(encoding="utf-8").strip()
        if secret_key:
            key_path.chmod(0o600)
            return secret_key
    secret_key = secrets.token_urlsafe(48)
    file_descriptor = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(file_descriptor, "w", encoding="utf-8") as key_file:
        key_file.write(secret_key)
    return secret_key


def get_ops_agent_secret_key() -> str:
    secret_key = os.environ.get("OPS_AGENT_SECRET_KEY", "").strip()
    if secret_key:
        return secret_key
    if os.environ.get("OPS_AGENT_DESKTOP") == "true" and os.environ.get("OPS_AGENT_DATA_DIR"):
        return _desktop_secret_key()
    if os.environ.get("PYTEST_CURRENT_TEST") or os.environ.get("OPS_AGENT_ENV") in {"dev", "test"}:
        return "dev-secret-key"
    raise RuntimeError("OPS_AGENT_SECRET_KEY must be set")
