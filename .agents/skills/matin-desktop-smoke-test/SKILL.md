---
name: matin-desktop-smoke-test
description: Verify Copilot's MATIN Desktop MCP connection and run the project's non-destructive smoke checks.
disable-model-invocation: true
---

# MATIN Desktop Commander — Copilot smoke test

Run this as a Copilot **Agent** task in the open workspace.

## Goal
Verify that GitHub Copilot can use the configured `matin-desktop` MCP server and that the server is actually connected to the running Windows desktop through MATIN Desktop Commander.

## Rules
- Do not modify source code, settings, credentials, or the running MATIN application.
- Do not install packages or change machine configuration.
- Use the `matin-desktop` MCP tools for desktop inspection; do not substitute shell commands for those checks.
- Do not call write, move, terminate, or other destructive tools.
- Never read or print tokens, passwords, browser profiles, or secret files.

## Checks
1. Confirm that the `matin-desktop` MCP server is listed and connected. If it is unavailable, report the exact MCP startup/connection error; do not silently fall back.
2. Call MATIN tools `computer_status` and `system_info`.
3. Call MATIN tool `list_files` for the workspace root and `inspect_project` for this project.
4. Compare the results with the actual workspace and report any discrepancy.
5. Run the existing project test suite with the normal project test command. Report the exact test count, failures, and warnings.
6. Do not claim success unless the MCP tool calls returned real results and the tests completed.

## Final report
Return a compact table with: check, tool/command used, observed result, pass/fail. Include any blocker that requires the user to sign in to GitHub Copilot or approve a tool call.
