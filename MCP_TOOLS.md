# MCP tool catalog

The local `CoreEngine` currently registers **35 tools**. MCP clients discover
the current catalogue through `tools/list`; names and input schemas are the
source of truth. This list describes the current implementation, not a promise
that every action succeeds on every Windows configuration.

## Computer and processes

| Tool | Purpose |
| --- | --- |
| `computer_status` | Reports online status, platform, and boot time. |
| `system_info` | Reports operating system and machine information. |
| `disk_usage` | Reports capacity and free/used space for a validated path. |
| `memory_usage` | Reports system memory values. |
| `process_list` | Alias for listing processes. |
| `list_processes` | Lists process metadata, subject to OS access limitations. |
| `process_info` | Reports selected metadata for a process ID. |
| `terminate_process` | Terminates a process only when enabled and locally confirmed. |

## Files and directories

| Tool | Purpose |
| --- | --- |
| `list_files` | Lists entries in an allowed directory; optional recursion. |
| `read_file` | Reads a UTF-8 text file under an allowed root. |
| `write_file` | Creates or overwrites a file under an allowed root after local GUI confirmation. |
| `create_directory` | Creates a directory under an allowed root after local GUI confirmation. |
| `search_files` | Searches allowed directory trees by filename pattern. |
| `search_in_files` | Searches text files under an allowed directory. |
| `get_file_info` | Reports file or directory metadata. |
| `copy_file` | Copies a file to a validated destination after local GUI confirmation. |
| `move_file` | Moves a file to a validated destination after local GUI confirmation. |

## Command execution

| Tool | Purpose |
| --- | --- |
| `run_powershell` | Retained for compatibility; disabled until operating-system-level isolation is implemented. |
| `run_cmd` | Retained for compatibility; disabled until operating-system-level isolation is implemented. |
| `run_python` | Retained for compatibility; disabled until operating-system-level isolation is implemented. |
| `run_command` | Retained for compatibility; disabled until operating-system-level isolation is implemented. |

The command tools return a structured error and do not start a process. GUI
confirmation alone is not an execution sandbox.

## Git

| Tool | Purpose |
| --- | --- |
| `git_status` | Runs `git status --short --branch` in a validated working directory. |
| `git_diff` | Returns a diff summary/stat, staged or unstaged. |
| `git_log` | Returns a bounded one-line commit history. |
| `git_branch_list` | Lists local branches. |
| `git_show` | Returns a commit summary/stat for the requested revision. |

## Python and tests

| Tool | Purpose |
| --- | --- |
| `python_version` | Reports the `python` executable's version. |
| `pip_list` | Returns installed packages in JSON form. |
| `run_pytest` | Retained for compatibility; disabled until operating-system-level isolation is implemented. |
| `run_python_tests` | Retained for compatibility; disabled until operating-system-level isolation is implemented. |
| `inspect_python_project` | Finds common Python project marker files. |

## Project helpers

| Tool | Purpose |
| --- | --- |
| `create_project` | Creates a new project directory after local GUI confirmation. |
| `inspect_project` | Reports whether a directory has Python/Git project markers. |
| `read_project_structure` | Returns a bounded directory tree, excluding reparse points. |
| `run_project_tests` | Retained for compatibility; disabled until operating-system-level isolation is implemented. |

## Policy and transport notes

- Local stdio exposes the CoreEngine catalogue to the client process that
  launches it.
- Local Streamable HTTP requires the desktop API Bearer token.
- The Remote Agent filters remote terminal and write tools unless each policy
  is explicitly enabled in the desktop app. CoreEngine still disables
  arbitrary execution; remote process termination and remote overwrites are
  not offered.
- Every file mutation requires a fresh local GUI confirmation. Without a GUI
  confirmation callback, mutation requests fail closed over stdio, HTTP, and
  remote transports.
- Tool calls may fail because of allowed-root restrictions, permissions,
  missing programs, OS limitations, or confirmation requirements.
