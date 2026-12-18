from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
import os
import stat

SECRET_NAMES = {
    ".env", ".git-credentials", "credentials.json", "id_rsa", "id_ed25519",
}


class SecurityError(PermissionError):
    pass


class SecurityManager:
    def __init__(
        self,
        allowed_roots: list[Path],
        *,
        confirmation: Callable[[str], bool] | None = None,
        allow_delete: bool = False,
        allow_process_terminate: bool = False,
        max_file_size_bytes: int = 20 * 1024 * 1024,
    ) -> None:
        self.allowed_roots = [self._resolve_root(path) for path in allowed_roots]
        self.confirmation = confirmation
        self.allow_delete = allow_delete
        self.allow_process_terminate = allow_process_terminate
        self.max_file_size_bytes = max_file_size_bytes

    @staticmethod
    def _resolve_root(path: Path) -> Path:
        if SecurityManager._is_windows_network_path(str(path)):
            raise SecurityError("Network paths are not allowed")
        return path.expanduser().resolve(strict=False)

    def validate_path(self, path: str | Path, *, write: bool = False) -> Path:
        raw_path = os.fspath(path)
        if self._is_windows_network_path(raw_path):
            raise SecurityError("Network paths are not allowed")
        if os.name == "nt":
            _drive, tail = os.path.splitdrive(raw_path.replace("/", "\\"))
            if ":" in tail:
                raise SecurityError("Alternate data streams are not allowed")

        candidate = Path(path).expanduser()
        if not candidate.is_absolute():
            raise SecurityError("Relative paths are not allowed")
        lexical = Path(os.path.abspath(candidate))
        self._reject_reparse_components(lexical)
        resolved = lexical.resolve(strict=False)
        if not any(self._is_within(resolved, root) for root in self.allowed_roots):
            raise SecurityError("Path is outside allowed roots")
        if resolved.name.lower() in SECRET_NAMES:
            raise SecurityError("Access to secret/configuration files is denied")
        if resolved.exists():
            info = resolved.lstat()
            if not stat.S_ISDIR(info.st_mode) and info.st_nlink > 1:
                raise SecurityError("Hard-linked files are not allowed")
        return resolved

    def validate_existing_path(self, path: str | Path, *, write: bool = False) -> Path:
        candidate = self.validate_path(path, write=write)
        if not candidate.exists():
            raise SecurityError("Path does not exist")
        return candidate

    def ensure_parent_directories(self, path: str | Path) -> None:
        candidate = self.validate_path(path, write=True)
        roots = [
            root for root in self.allowed_roots
            if self._is_within(candidate.parent, root)
        ]
        if not roots:
            raise SecurityError("Parent path is outside allowed roots")
        root = max(roots, key=lambda item: len(item.parts))
        directory_flags = (
            os.O_RDONLY
            | getattr(os, "O_BINARY", 0)
            | getattr(os, "O_DIRECTORY", 0)
            | getattr(os, "O_NOFOLLOW", 0)
        )
        descriptors = []
        current = root
        try:
            if os.name == "nt":
                root_descriptor = self._open_windows_directory(root)
            else:
                root_descriptor = os.open(root, directory_flags)
            descriptors.append(root_descriptor)
            if not stat.S_ISDIR(os.fstat(root_descriptor).st_mode):
                raise SecurityError("Allowed root is not a directory")
            final = self._final_path(root_descriptor)
            if not self._same_path(final, root):
                raise SecurityError("Allowed root changed after validation")

            for component in candidate.parent.relative_to(root).parts:
                parent_descriptor = descriptors[-1]
                created = False
                if os.name != "nt":
                    try:
                        os.mkdir(component, dir_fd=parent_descriptor)
                    except FileExistsError:
                        pass
                    else:
                        created = True
                try:
                    child_descriptor = self._open_relative_descriptor(
                        parent_descriptor, component, directory_flags, directory=True
                    )
                except OSError:
                    if created:
                        os.rmdir(component, dir_fd=parent_descriptor)
                    raise

                verified = False
                try:
                    info = os.fstat(child_descriptor)
                    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
                    expected = current / component
                    final = self._final_path(child_descriptor)
                    if (
                        not stat.S_ISDIR(info.st_mode)
                        or getattr(info, "st_file_attributes", 0) & reparse_flag
                        or not self._same_path(final, expected)
                        or not any(
                            self._is_within(final, allowed)
                            for allowed in self.allowed_roots
                        )
                    ):
                        raise SecurityError("Parent path changed after validation")
                    verified = True
                finally:
                    if not verified:
                        os.close(child_descriptor)
                        if created:
                            os.rmdir(component, dir_fd=parent_descriptor)
                descriptors.append(child_descriptor)
                current = expected
        finally:
            for descriptor in reversed(descriptors):
                os.close(descriptor)

    def open_validated(
        self, path: str | Path, flags: int, *, write: bool = False
    ) -> tuple[int, Path]:
        candidate = (
            self.validate_path(path, write=True)
            if write else self.validate_existing_path(path)
        )
        open_flags = flags | getattr(os, "O_BINARY", 0)
        if os.name != "nt":
            open_flags |= getattr(os, "O_NOFOLLOW", 0)
        created_exclusively = bool(
            flags & os.O_CREAT and flags & os.O_EXCL
        )
        directory_descriptor = None
        descriptor = None
        verified = False
        try:
            if os.name == "nt" and created_exclusively:
                directory_descriptor = self._open_windows_directory(candidate.parent)
                parent_path = self._final_path(directory_descriptor)
                parent = directory_descriptor
            elif os.name != "nt":
                if os.open not in os.supports_dir_fd:
                    raise SecurityError("Secure relative file access is unavailable")
                directory_flags = (
                    os.O_RDONLY
                    | getattr(os, "O_DIRECTORY", 0)
                    | getattr(os, "O_NOFOLLOW", 0)
                )
                directory_descriptor = os.open(candidate.parent, directory_flags)
                if not stat.S_ISDIR(os.fstat(directory_descriptor).st_mode):
                    raise SecurityError("Parent path is not a directory")
                parent_path = self._final_path(directory_descriptor)
                parent = directory_descriptor
            else:
                parent_path = candidate.parent
                parent = None

            if parent is not None:
                if not self._same_path(parent_path, candidate.parent):
                    raise SecurityError("Parent path changed after validation")
                if not any(
                    self._is_within(parent_path, root) for root in self.allowed_roots
                ):
                    raise SecurityError("Parent path is outside allowed roots")
                descriptor = self._open_relative_descriptor(
                    parent, candidate.name, open_flags
                )
            else:
                descriptor = self._open_descriptor(candidate, open_flags)

            if descriptor is None:
                raise SecurityError("Could not open the validated file")
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
                raise SecurityError("Opened path is not a regular single-link file")
            reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
            if getattr(info, "st_file_attributes", 0) & reparse_flag:
                raise SecurityError("Symbolic links and junctions are not allowed")

            final = self._final_path(descriptor)
            if not self._same_path(final, candidate):
                raise SecurityError("Path changed after validation")
            if not any(self._is_within(final, root) for root in self.allowed_roots):
                raise SecurityError("Path is outside allowed roots")
            if final.name.lower() in SECRET_NAMES:
                raise SecurityError("Access to secret/configuration files is denied")
            current = (
                self.validate_path(candidate, write=True)
                if write else self.validate_existing_path(candidate)
            )
            if not self._same_path(current, candidate):
                raise SecurityError("Path changed after validation")
            verified = True
            return descriptor, final
        finally:
            try:
                if not verified and descriptor is not None:
                    try:
                        if created_exclusively:
                            self._remove_created_file(
                                descriptor, candidate, directory_descriptor
                            )
                    finally:
                        os.close(descriptor)
            finally:
                if directory_descriptor is not None:
                    os.close(directory_descriptor)

    @staticmethod
    def _open_descriptor(path: Path, flags: int) -> int:
        if os.name != "nt":
            return os.open(path, flags, 0o666)

        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = (
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        )
        create_file.restype = wintypes.HANDLE
        access = 0
        if flags & os.O_RDWR:
            access |= 0x80000000 | 0x40000000
        elif flags & os.O_WRONLY:
            access |= 0x40000000
        else:
            access |= 0x80000000
        if flags & os.O_CREAT:
            access |= 0x00010000
        disposition = 3
        if flags & os.O_CREAT:
            disposition = 1 if flags & os.O_EXCL else 4
        handle = create_file(
            str(path), access, 0x00000001 | 0x00000002, None, disposition,
            0x00000080 | 0x00200000, None,
        )
        invalid_handle = ctypes.c_void_p(-1).value
        if handle == invalid_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        descriptor_flags = flags & (
            getattr(os, "O_APPEND", 0)
            | getattr(os, "O_BINARY", 0)
            | os.O_WRONLY
            | os.O_RDWR
        )
        try:
            return msvcrt.open_osfhandle(handle, descriptor_flags)
        except OSError:
            kernel32.CloseHandle(handle)
            raise

    @staticmethod
    def _open_windows_directory(path: Path) -> int:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create_file = kernel32.CreateFileW
        create_file.argtypes = (
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        )
        create_file.restype = wintypes.HANDLE
        handle = create_file(
            str(path), 0x00100000 | 0x00000001 | 0x00000020 | 0x00000080,
            0x00000001 | 0x00000002, None, 3, 0x02000000, None,
        )
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return msvcrt.open_osfhandle(
                handle, os.O_RDONLY | getattr(os, "O_BINARY", 0)
            )
        except OSError:
            close_handle = kernel32.CloseHandle
            close_handle.argtypes = (wintypes.HANDLE,)
            close_handle.restype = wintypes.BOOL
            close_handle(handle)
            raise

    @staticmethod
    def _open_relative_descriptor(
        parent: int, name: str, flags: int, *, directory: bool = False
    ) -> int:
        if os.name != "nt":
            if directory:
                return os.open(name, flags, dir_fd=parent)
            return os.open(name, flags, 0o666, dir_fd=parent)

        # RootDirectory keeps the child open anchored to the verified parent handle.
        import ctypes
        import msvcrt
        from ctypes import wintypes

        class UnicodeString(ctypes.Structure):
            _fields_ = [
                ("length", wintypes.USHORT),
                ("maximum_length", wintypes.USHORT),
                ("buffer", wintypes.LPWSTR),
            ]

        class ObjectAttributes(ctypes.Structure):
            _fields_ = [
                ("length", wintypes.ULONG),
                ("root_directory", wintypes.HANDLE),
                ("object_name", ctypes.POINTER(UnicodeString)),
                ("attributes", wintypes.ULONG),
                ("security_descriptor", wintypes.LPVOID),
                ("security_quality_of_service", wintypes.LPVOID),
            ]

        class IoStatusBlock(ctypes.Structure):
            _fields_ = [
                ("status", wintypes.LPVOID),
                ("information", ctypes.c_size_t),
            ]

        encoded_name = name.encode("utf-16-le")
        name_buffer = ctypes.create_unicode_buffer(name)
        unicode_name = UnicodeString(
            len(encoded_name),
            len(encoded_name) + ctypes.sizeof(wintypes.WCHAR),
            ctypes.cast(name_buffer, wintypes.LPWSTR),
        )
        attributes = ObjectAttributes(
            ctypes.sizeof(ObjectAttributes), msvcrt.get_osfhandle(parent),
            ctypes.pointer(unicode_name),
            0x00000040, None, None,
        )
        io_status = IoStatusBlock()
        file_handle = wintypes.HANDLE()
        if directory:
            desired_access = 0x00100000 | 0x00000080 | 0x00000001 | 0x00000020
            disposition = 3
            file_attributes = 0x00000010
            options = 0x00000001 | 0x00000020 | 0x00200000
        else:
            desired_access = 0x00100000 | 0x00000080
            if flags & os.O_RDWR:
                desired_access |= 0x00000001 | 0x00000002
            elif flags & os.O_WRONLY:
                desired_access |= 0x00000002
            else:
                desired_access |= 0x00000001
            if flags & os.O_CREAT and flags & os.O_EXCL:
                desired_access |= 0x00010000
                disposition = 2
            elif flags & os.O_CREAT:
                disposition = 3
            else:
                disposition = 1
            file_attributes = 0x00000080 if flags & os.O_CREAT else 0
            options = 0x00000020 | 0x00000040 | 0x00200000

        ntdll = ctypes.WinDLL("ntdll")
        create_file = ntdll.NtCreateFile
        create_file.argtypes = (
            ctypes.POINTER(wintypes.HANDLE), wintypes.ULONG,
            ctypes.POINTER(ObjectAttributes), ctypes.POINTER(IoStatusBlock),
            ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG, wintypes.ULONG,
            wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
        )
        create_file.restype = ctypes.c_long
        status = create_file(
            ctypes.byref(file_handle), desired_access, ctypes.byref(attributes),
            ctypes.byref(io_status), None, file_attributes, 0x00000001 | 0x00000002,
            disposition, options, None, 0,
        )
        if status < 0:
            to_dos_error = ntdll.RtlNtStatusToDosError
            to_dos_error.argtypes = (ctypes.c_long,)
            to_dos_error.restype = wintypes.ULONG
            raise ctypes.WinError(to_dos_error(status))

        descriptor_flags = (
            os.O_RDONLY | getattr(os, "O_BINARY", 0)
            if directory else flags & (
                getattr(os, "O_APPEND", 0)
                | getattr(os, "O_BINARY", 0)
                | os.O_WRONLY
                | os.O_RDWR
            )
        )
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        try:
            return msvcrt.open_osfhandle(file_handle.value, descriptor_flags)
        except OSError:
            kernel32.CloseHandle(file_handle)
            raise

    @staticmethod
    def _final_path(descriptor: int) -> Path:
        if os.name == "nt":
            import msvcrt

            return SecurityManager._final_path_for_handle(
                msvcrt.get_osfhandle(descriptor)
            )

        for descriptor_root in ("/proc/self/fd", "/dev/fd"):
            try:
                final = Path(os.readlink(f"{descriptor_root}/{descriptor}"))
            except OSError:
                continue
            if final.is_absolute():
                return final
        try:
            import fcntl
            get_path = getattr(fcntl, "F_GETPATH", None)
            if get_path is not None:
                result = fcntl.fcntl(descriptor, get_path, b"\0" * 1024)
                return Path(os.fsdecode(result.split(b"\0", 1)[0]))
        except OSError:
            pass
        raise SecurityError("Cannot verify the opened file path")

    @staticmethod
    def _final_path_for_handle(handle: int) -> Path:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        get_final_path = kernel32.GetFinalPathNameByHandleW
        get_final_path.argtypes = (
            wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
        )
        get_final_path.restype = wintypes.DWORD
        buffer = ctypes.create_unicode_buffer(32768)
        length = get_final_path(handle, buffer, len(buffer), 0)
        if not length or length >= len(buffer):
            raise ctypes.WinError(ctypes.get_last_error())
        final = buffer.value
        if final.startswith("\\\\?\\UNC\\"):
            final = "\\\\" + final[8:]
        elif final.startswith("\\\\?\\"):
            final = final[4:]
        return Path(final)

    @staticmethod
    def _same_path(first: Path, second: Path) -> bool:
        return os.path.normcase(os.path.abspath(first)) == os.path.normcase(
            os.path.abspath(second)
        )

    @staticmethod
    def _remove_created_file(
        descriptor: int, path: Path, directory_descriptor: int | None
    ) -> None:
        if os.name == "nt":
            import ctypes
            import msvcrt
            from ctypes import wintypes

            class FileDispositionInfo(ctypes.Structure):
                _fields_ = [("delete_file", wintypes.BOOL)]

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            set_file_info = kernel32.SetFileInformationByHandle
            set_file_info.argtypes = (
                wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            )
            set_file_info.restype = wintypes.BOOL
            disposition = FileDispositionInfo(True)
            if not set_file_info(
                msvcrt.get_osfhandle(descriptor), 4, ctypes.byref(disposition),
                ctypes.sizeof(disposition),
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            return

        if directory_descriptor is None:
            raise SecurityError("Cannot safely clean up the rejected file")
        try:
            current = os.stat(
                path.name, dir_fd=directory_descriptor, follow_symlinks=False
            )
        except FileNotFoundError:
            return
        opened = os.fstat(descriptor)
        if (current.st_dev, current.st_ino) == (opened.st_dev, opened.st_ino):
            os.unlink(path.name, dir_fd=directory_descriptor)

    @staticmethod
    def _is_windows_network_path(path: str) -> bool:
        return os.name == "nt" and path.replace("/", "\\").startswith("\\\\")

    @staticmethod
    def is_reparse_point(path: Path) -> bool:
        info = path.lstat()
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        return stat.S_ISLNK(info.st_mode) or bool(
            getattr(info, "st_file_attributes", 0) & reparse_flag
        )

    @classmethod
    def _reject_reparse_components(cls, path: Path) -> None:
        current = Path(path.anchor)
        for component in path.parts[1:]:
            current /= component
            try:
                if cls.is_reparse_point(current):
                    raise SecurityError("Symbolic links and junctions are not allowed")
            except FileNotFoundError:
                break

    @staticmethod
    def _is_within(candidate: Path, root: Path) -> bool:
        try:
            candidate.relative_to(root)
            return True
        except ValueError:
            return False

    def require_confirmation(self, operation: str) -> None:
        if self.confirmation is None or not self.confirmation(operation):
            raise SecurityError("Operation requires explicit confirmation")

    def validate_file_size(self, size: int) -> None:
        if size > self.max_file_size_bytes:
            raise SecurityError("File exceeds the maximum allowed size")
