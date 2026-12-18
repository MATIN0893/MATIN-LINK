from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import os


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _windows_crypto():
    if os.name != "nt":
        raise OSError("Windows DPAPI is required to protect local credentials")
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    crypt32.CryptProtectData.argtypes = (
        ctypes.POINTER(_DataBlob), wintypes.LPCWSTR,
        ctypes.POINTER(_DataBlob), wintypes.LPVOID, wintypes.LPVOID,
        wintypes.DWORD, ctypes.POINTER(_DataBlob),
    )
    crypt32.CryptProtectData.restype = wintypes.BOOL
    crypt32.CryptUnprotectData.argtypes = (
        ctypes.POINTER(_DataBlob), ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DataBlob), wintypes.LPVOID, wintypes.LPVOID,
        wintypes.DWORD, ctypes.POINTER(_DataBlob),
    )
    crypt32.CryptUnprotectData.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = (wintypes.HLOCAL,)
    kernel32.LocalFree.restype = wintypes.HLOCAL
    return crypt32, kernel32


def _input_blob(value: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buffer = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
    return _DataBlob(len(value), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))), buffer


def protect_secret(value: str) -> str:
    if not value:
        raise ValueError("Secret must not be empty")
    crypt32, kernel32 = _windows_crypto()
    input_blob, input_buffer = _input_blob(value.encode("utf-8"))
    output_blob = _DataBlob()
    try:
        if not crypt32.CryptProtectData(
            ctypes.byref(input_blob),
            "MATIN Desktop Commander API token",
            None,
            None,
            None,
            0x1,
            ctypes.byref(output_blob),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        encrypted = ctypes.string_at(output_blob.pbData, output_blob.cbData)
        return base64.b64encode(encrypted).decode("ascii")
    finally:
        if output_blob.pbData:
            kernel32.LocalFree(output_blob.pbData)
        ctypes.memset(input_buffer, 0, len(input_buffer))


def unprotect_secret(value: str) -> str:
    try:
        encrypted = base64.b64decode(value, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("Protected secret is not valid base64") from exc
    if not encrypted:
        raise ValueError("Protected secret is empty")

    crypt32, kernel32 = _windows_crypto()
    input_blob, input_buffer = _input_blob(encrypted)
    output_blob = _DataBlob()
    try:
        if not crypt32.CryptUnprotectData(
            ctypes.byref(input_blob),
            None,
            None,
            None,
            None,
            0x1,
            ctypes.byref(output_blob),
        ):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(
                output_blob.pbData, output_blob.cbData
            ).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("Protected secret is not valid UTF-8") from exc
    finally:
        if output_blob.pbData:
            ctypes.memset(output_blob.pbData, 0, output_blob.cbData)
            kernel32.LocalFree(output_blob.pbData)
        ctypes.memset(input_buffer, 0, len(input_buffer))
