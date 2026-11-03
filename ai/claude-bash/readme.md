# claude-bash

A `bash.exe` for Claude Code on Windows that keeps backslashes in Bash tool commands.

## The problem

Claude Code starts Git for Windows' `bash.exe` with the command as one `-c` argument, quoted by the Microsoft C runtime's rules: a backslash is doubled only where a double quote follows it. The MSYS2 runtime under bash splits its command line by Cygwin's rules, which take every `\\` inside double quotes as one backslash. So a run of n backslashes not followed by `"` reaches bash as ceil(n/2): `printf '%s' 'a\\b'` prints `a\b`, in single quotes and quoted heredocs alike.

`claude-bash.c` splits its own command line by the C runtime's rules, which is how Claude Code built it, quotes each argument again for the MSYS2 runtime, and starts Git's `bash.exe` with that; it passes on the exit code, stdin and the console. It is a plain Windows program importing kernel32.dll alone, since one linked to `msys-2.0.dll` would split its command line the Cygwin way too. Each command takes about 15 ms more.

The MSYS2 runtime also cuts every double-quoted argument to 8186 characters, with no error, whether or not the wrapper is used, so a Bash tool command of more than about 8000 characters reaches bash cut. The wrapper refuses such an argument with `claude-bash: argument 2 is 9000 characters, but bash would get only the first 8186`, and a command line that would exceed Windows' limit of 32766 characters once quoted, with exit code 126 for both.

## Setup

Run `./install.sh` in MSYS2; it builds `bash.exe` with MSYS2's `gcc` and puts it into `~/bin/claude-bash/`, or the folder given, which must not be on `PATH`. Then, in `~/.claude/settings.json`:

```json
"env": {
  "CLAUDE_CODE_GIT_BASH_PATH": "C:\\Users\\<user>\\bin\\claude-bash\\bash.exe"
}
```

Claude Code reads it at startup. A path that does not exist is ignored, and Git Bash is found as usual. The wrapper starts `$CLAUDE_BASH_TARGET` if set, else `C:\Program Files\Git\bin\bash.exe`.

A SessionStart hook checks every session in either direction, since hooks run through the same `bash.exe` as the Bash tool: without the wrapper two backslashes arrive as one, and if a later Claude Code quotes its arguments differently, the wrapper would double them. It counts rather than compares, since a comparison in the same command would be changed the same way, and tells both Claude and the user:

```json
"SessionStart": [{"hooks": [{"type": "command", "command": "n=$(printf %s 'a\\\\b' | wc -c); [ \"$n\" -eq 4 ] || { if [ \"$n\" -lt 4 ]; then w='lose backslashes: is CLAUDE_CODE_GIT_BASH_PATH the claude-bash wrapper?'; else w='gain backslashes: Claude Code quotes differently now, so the claude-bash wrapper must go.'; fi; m=\"Bash tool commands $w Two backslashes in a row reached bash as $((n - 2)). Until fixed, put text with backslash runs into a file with the Write tool.\"; printf '{\"systemMessage\": \"%s\", \"hookSpecificOutput\": {\"hookEventName\": \"SessionStart\", \"additionalContext\": \"%s\"}}' \"$m\" \"$m\"; }"}]}]
```

## Testing

`test_wrapper.py <git bash.exe> <wrapper bash.exe>` sends 38 strings through each, as an argument and inside a `-c` script, and checks exit codes, stdin, timing, what happens when the program is killed, and the wrapper's length limits. Git's `bash.exe` gets 22 of the 75 wrong, the wrapper none. Checked on Claude Code 2.1.309 with Git for Windows' MSYS2 runtime 3.6.10: with the wrapper set, a Bash tool command `printf '%s|' '1\x' '2\\x' '3\\\x' '4\\\\x'` prints exactly that, where without it two and three backslashes come out as one and two, four as two; and the hook stays silent, warns that commands lose backslashes with Git Bash or a missing path, and that they gain them through a chain of two wrappers.
