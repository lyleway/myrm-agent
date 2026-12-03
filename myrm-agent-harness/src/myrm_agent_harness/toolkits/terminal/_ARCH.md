# terminal/

## Overview
Interactive terminals for a host that puts a shell, or a vendor's login command, in front of a person through a terminal emulator such as xterm.js. A process runs on a pseudo terminal that is its controlling terminal, so Ctrl-C reaches the foreground job, the shell does job control and a full-screen program draws properly. A POSIX pty and a Windows ConPTY sit behind one `Terminal` contract: the host reads output bytes, writes keystrokes, resizes the window and closes the terminal, and never branches on the platform. The host owns who may open a terminal, where it starts and what it inherits; the toolkit owns the pty, the window size and the cleanup of the process tree.

Public surface for hosts that embed the harness: `myrm_agent_harness.api.terminal`.

## File & Submodule Index

| File | Role | Description | I/O/P |
|------|------|-------------|-------|
| __init__.py | Package | Re-exports `open_terminal`, `terminal_supported`, `Terminal`, `TerminalSize`, `TerminalUnavailableError`, `DEFAULT_TERM` and `MAX_TERMINAL_DIMENSION`. | ✅ |
| types.py | Core | The platform-neutral contract: the validated `TerminalSize`, the `Terminal` handle (read, write, resize, wait, close) and `TerminalUnavailableError`. | ✅ |
| factory.py | Core | `open_terminal` checks the arguments, adds `TERM`, leaves out the names that tell a process a pipeline started its host (`CI`, `CONTINUOUS_INTEGRATION`, `CI_*`) and opens the terminal on the pty facility of the host; `terminal_supported` tells whether the host can. The platform modules are imported on the platform that uses them only. | ✅ |
| posix.py | Core | POSIX implementation: a stdlib pty, the child leads a session and takes the pty as its controlling terminal, output is read on the event loop (no thread), the host keeps its end of the pty until the output has been read, the end of the process ends the output, close hangs the process tree up with SIGHUP and kills what is left. | ✅ |
| windows.py | Core | Windows implementation over pywinpty: a reader thread pumps console output into the loop, a one-worker executor performs writes in order, close ends the whole tree with `taskkill`. | ✅ |
| output_buffer.py | Core | Flow control between the reader and the consumer: past a high-water mark the reader pauses, so the process blocks in its own write instead of filling memory. | ✅ |

## Architecture

```
host (xterm.js behind a WebSocket)
  └─ open_terminal(argv, cwd, env, size) ──► Terminal
        ├─ PosixTerminal    pty.openpty ─ child: setsid + TIOCSCTTY ─ loop.add_reader(master)
        └─ WindowsTerminal  pywinpty PtyProcess ─ reader thread ─ call_soon_threadsafe

  output:  pty ─► OutputBuffer ─► Terminal.read()      (bytes, escape sequences untouched)
  input:   Terminal.write() ─► pty                      (partial writes wait for the descriptor)
  close:   SIGHUP to the group and every descendant ─► grace ─► SIGKILL ─► release the pty
```

## Key Design Decisions

1. **The process owns the terminal.** A hook in the child starts a session (`setsid`) and takes the pty as its controlling terminal (`TIOCSCTTY`); without that, Ctrl-C and job control silently do nothing. The hook runs between fork and exec and touches only names bound before the fork. It names the pty by its descriptor and starts the session itself, because event loops disagree about what the child already has when the hook runs: the default loop has made the pty its standard input, uvloop (which the server runs on) has not, and a hook that reads descriptor 0 fails there with `Exception occurred in preexec_fn` while passing every test on the default loop. `tests/services/terminal/test_on_uvloop.py` of the server pins it.
2. **The end of the process ends the output.** A job that outlives its shell (one that ignores SIGHUP, as `nohup` does) keeps the pty open for ever, so waiting for the hang-up of the pty would never end the stream. After the process exits, what it wrote is read from the kernel buffer and the output ends there.
3. **The host holds the slave until the output is read.** macOS throws away output nobody has read when the last holder of the slave goes, and a session leader with a controlling terminal does not finish exiting before its output is read while the host still holds the slave (measured on Darwin 25.5: the process sits in the exiting state until the master reads). So the terminal keeps the slave descriptor itself, the process exit waits for the consumer, and nothing is lost; the descriptor is closed on a thread of its own once the output has ended, because the last close of a pty with unread output waits for a reader and the reader runs on the loop. On Linux the process exits at once and the exit watcher reads what the kernel still holds.
4. **A closing terminal reads and drops.** Close keeps reading the output and throws it away: a process that is blocked in its own write, or on macOS cannot exit before its output is read, would otherwise outlive the hang-up for ever behind a paused reader. Output that arrives after close began is not queued; what was queued before stays readable.
5. **SIGHUP, not SIGTERM.** An interactive shell ignores SIGTERM and exits on SIGHUP, which is also what a closing terminal window sends; `kill_process_tree` takes the polite signal as a parameter. Descendants that left the group are found with psutil and hung up too; whatever survives the grace period is killed.
6. **Backpressure instead of a growing buffer.** A pty that is not read fills its kernel buffer and blocks the writer, exactly as a slow terminal does; `OutputBuffer` pauses the reader at 1 MiB of unread output and resumes at half.
7. **Windows is a different mechanism, same contract.** pywinpty reads and writes with blocking calls, so a thread feeds the loop and writes run on a dedicated one-worker executor; Windows has no SIGHUP, so close ends the tree at once and lets a reader that flow control holds back run to the end of the console. The extra is `terminal` (`pywinpty` on `win32` only); a POSIX host installs nothing.
8. **A terminal has a person at it.** A process that finds `CI`, `CONTINUOUS_INTEGRATION`, a `CI_*` name or `GITHUB_ACTIONS` stops being interactive: the Gemini CLI prints "Please set an Auth method" and exits instead of showing its sign-in menu (reproduced with Gemini CLI 0.71.1 on a real pty by setting `CI=true`, and again by setting `GITHUB_ACTIONS=true` alone, which is what the runners of the real-binary contract had left once `CI` was dropped; its Ink UI asks the `is-in-ci` package for the first three). A host that itself runs in a pipeline, or a user who exports `CI` in a shell profile, would hand the marker on to a terminal that was opened for a person, so `open_terminal` leaves those names, and the variable by which each common pipeline announces itself (GitHub Actions, GitLab CI, CircleCI, Travis, Buildkite, Jenkins, Azure Pipelines, TeamCity, AppVeyor, Drone), out of the environment; the person can still type `CI=true command`. The other environment is the host's.
9. **A write ends with the process, whatever the kernel does.** Whether a kernel refuses input for a pty whose process is gone differs between hosts: macOS fails the write, Linux takes the bytes while a job keeps the pty open. So `write` refuses once the process has exited, and the exit fails a write that is waiting for the pty to take more, without waiting for a kernel report. A descriptor leaves the event loop before it is closed: a registration that outlives it makes the next pty that is given the same number fail to register on Linux (epoll), and the loop of a server outlives every terminal.
10. **Mechanism only.** Who may open a terminal, the starting directory, the rest of the inherited environment, session lifetime and scrollback belong to the host.

## Tests

- `tests/toolkits/terminal/test_posix_terminal.py` — a real pty (CI jobs `Terminal (real pty on Linux)` and `Terminal (real pty on macOS)`): output and exit codes, echo, controlling terminal, size and SIGWINCH, Ctrl-C, raw bytes, hang-up of jobs, escalation to SIGKILL, descriptor accounting, no pipeline marker in the process's environment
- `tests/toolkits/terminal/test_posix_terminal_flow.py` — the same real pty under pressure (same CI jobs): large and concurrent writes, backpressure and a reader that is held back, input after the exit or the close, and the writes that wait for the pty
- `tests/toolkits/terminal/test_windows_terminal.py` — the Windows adapter against a double of pywinpty, on every host
- `tests/toolkits/terminal/test_windows_conpty.py` — a real ConPTY (Windows host only; CI job `Terminal (real ConPTY on Windows)`)
- `tests/toolkits/terminal/test_factory.py`, `test_types.py`, `test_output_buffer.py` — argument checks, platform switch, which environment names reach the process (pipeline markers do not), size validation, flow control

## Key Dependencies

- `toolkits.code_execution.session.process_tree` (POS: ends a shell and everything it started)
- `utils.os_compat` (POS: process-group control and the Windows switch)
- `pywinpty` (extra `terminal`, Windows only)
