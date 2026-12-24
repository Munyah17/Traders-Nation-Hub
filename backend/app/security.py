import base64
import ctypes
import os
from ctypes import wintypes


class DATA_BLOB(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


def _blob(data: bytes) -> tuple[DATA_BLOB, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    return DATA_BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte))), buf


def _free(blob: DATA_BLOB) -> None:
    if blob.pbData:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(blob.pbData, wintypes.HLOCAL))


def protect_text(value: str) -> str:
    if not value:
        return ""
    if os.name != "nt":
        raise RuntimeError("secret storage currently requires Windows DPAPI")
    raw = value.encode("utf-8")
    source, _keep = _blob(raw)
    output = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptProtectData(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(output)):
        raise RuntimeError("Windows DPAPI encryption failed")
    try:
        encrypted = ctypes.string_at(output.pbData, output.cbData)
        return "dpapi:" + base64.b64encode(encrypted).decode("ascii")
    finally:
        _free(output)


def unprotect_text(value: str) -> str:
    if not value:
        return ""
    if not value.startswith("dpapi:"):
        raise RuntimeError("unsupported secret format")
    raw = base64.b64decode(value[6:])
    source, _keep = _blob(raw)
    output = DATA_BLOB()
    if not ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(source), None, None, None, None, 0, ctypes.byref(output)):
        raise RuntimeError("Windows DPAPI decryption failed")
    try:
        return ctypes.string_at(output.pbData, output.cbData).decode("utf-8")
    finally:
        _free(output)
