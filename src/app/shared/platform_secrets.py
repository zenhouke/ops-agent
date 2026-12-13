"""OS-backed protection without launching platform command-line utilities."""
import ctypes
from ctypes import wintypes
import ctypes.util


def windows_protect(data: bytes, *, decrypt: bool = False) -> bytes:
    class Blob(ctypes.Structure):
        _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, output = Blob(len(data), buffer), Blob()
    loader = getattr(ctypes, 'WinDLL')
    crypt = loader('crypt32', use_last_error=True)
    kernel = loader('kernel32', use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                         ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise OSError('Windows credential protection failed')
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        kernel.LocalFree(output.data)


def mac_secret(account: str, value: str | None = None) -> str:
    security = ctypes.CDLL('/System/Library/Frameworks/Security.framework/Security')
    service, identity = b'com.opsagent.desktop', account.encode()
    find = security.SecKeychainFindGenericPassword
    find.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32, ctypes.c_char_p,
                     ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    find.restype = ctypes.c_int32
    size, pointer = ctypes.c_uint32(), ctypes.c_void_p()
    status = find(None, len(service), service, len(identity), identity, ctypes.byref(size), ctypes.byref(pointer), None)
    if status == 0:
        try:
            return ctypes.string_at(pointer, size.value).decode()
        finally:
            free = security.SecKeychainItemFreeContent
            free.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            free(None, pointer)
    if status != -25300 or value is None:
        raise OSError('macOS Keychain is unavailable or access was denied')
    add = security.SecKeychainAddGenericPassword
    add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_uint32,
                    ctypes.c_char_p, ctypes.c_uint32, ctypes.c_char_p, ctypes.c_void_p]
    add.restype = ctypes.c_int32
    raw = value.encode()
    if add(None, len(service), service, len(identity), identity, len(raw), raw, None) != 0:
        raise OSError('Unable to store the desktop key in macOS Keychain')
    return value


def linux_secret(account: str, value: str | None = None) -> str:
    library = ctypes.util.find_library('secret-1')
    if not library:
        raise OSError('Linux Secret Service library is unavailable')
    secret = ctypes.CDLL(library)
    secret.secret_schema_new.restype = ctypes.c_void_p
    secret.secret_schema_new.argtypes = [ctypes.c_char_p, ctypes.c_int]
    schema = secret.secret_schema_new(b'com.opsagent.desktop', 0, ctypes.c_char_p(b'account'), ctypes.c_int(0), ctypes.c_void_p())
    if not schema:
        raise OSError('Unable to create the desktop credential schema')
    secret.secret_schema_unref.argtypes = [ctypes.c_void_p]
    secret.secret_password_free.argtypes = [ctypes.c_void_p]
    secret.secret_password_lookup_sync.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    secret.secret_password_lookup_sync.restype = ctypes.c_void_p
    secret.secret_password_store_sync.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p,
                                                  ctypes.c_char_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    secret.secret_password_store_sync.restype = ctypes.c_int
    error = ctypes.c_void_p()
    try:
        pointer = secret.secret_password_lookup_sync(schema, None, ctypes.byref(error), ctypes.c_char_p(b'account'), ctypes.c_char_p(account.encode()), ctypes.c_void_p())
        if error.value:
            raise OSError('Linux Secret Service is unavailable or access was denied')
        if pointer:
            try:
                return ctypes.string_at(pointer).decode()
            finally:
                secret.secret_password_free(pointer)
        if value is None:
            raise OSError('Desktop credential is missing from Secret Service')
        stored = secret.secret_password_store_sync(schema, b'default', b'Ops Agent encryption key', value.encode(), None,
                    ctypes.byref(error), ctypes.c_char_p(b'account'), ctypes.c_char_p(account.encode()), ctypes.c_void_p())
        if not stored or error.value:
            raise OSError('Unable to store the desktop credential in Secret Service')
        return value
    finally:
        secret.secret_schema_unref(schema)
        if error.value:
            glib = ctypes.CDLL(ctypes.util.find_library('glib-2.0'))
            glib.g_error_free.argtypes = [ctypes.c_void_p]
            glib.g_error_free(error)
