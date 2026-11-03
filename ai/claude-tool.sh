#!/bin/bash
## Launch Claude Code, resuming this directory's session when there is exactly one of them, or the
## one named by its exact /rename title, or else by a prefix of its session id or title.
##
## Claude Code keeps a transcript per session at
##
##     ~/.claude/projects/<mangled directory>/<session id>.jsonl
##
## where the mangled name is the Windows form of the working directory with every character that is
## not a letter or a digit replaced by a hyphen: "C:\mts\git\tools" becomes "C--mts-git-tools".
##
## "c --delete <session>" moves a session out of Claude Code's sight: the transcript and the
## per-session directories go to ~/BACKUP/claude, keeping their layout relative to ~/.claude, so
## putting them back is a matter of moving them home again.
##
## "c --list [<directory>]" lists every session on the machine, newest first, or given a directory,
## only the sessions of that directory and of every directory below it, so "c --list ." lists this
## directory's tree: the session's directory in MSYS form on one line, its id, time of last write
## and title or opening prompt on the next, and an empty line between sessions.
##
## "c --move <new-path>" moves or renames the current directory and takes its sessions along: the
## transcript directories of the directory and of its subdirectories get the new mangled names, and
## the "cwd" recorded in their transcripts is rewritten. A relative new path is counted from the
## parent directory, so "c --move other-name" renames in place, and a new name that differs only in
## letter case is a case-only rename. The records shared by all sessions - folder settings in
## ~/.claude.json and prompt history in ~/.claude/history.jsonl - are updated too, which is safe
## only while no Claude Code process runs anywhere, since every process rewrites the first and
## appends to the second; so nothing is moved while any runs.
##
## "c --fork [<session>] <new-name>" starts a copy of a session under a new /rename title, leaving
## the original as it is, running or not: Claude Code copies its transcript as it stands into a new
## session and resumes that one. Without a session named, the one running in this directory is
## copied. A tool call still out in the original shows in the copy as interrupted.
##
## On a terminal, paths are shown in light cyan, session ids and opening prompts in light gray and
## titles in bright yellow, unless NO_COLOR is set; output that is redirected has no colors.
##
## A session is never started from a shell whose environment carries Claude Code's child-session
## marker: Claude Code would run it as a nested session and save no transcript.
# Written with the help of Claude Opus 5.

set -u

readonly CLAUDE_DIR="${HOME}/.claude"
readonly PROJECTS_DIR="${CLAUDE_DIR}/projects"
readonly ROSTER_DIR="${CLAUDE_DIR}/sessions"  # One <pid>.json per running Claude Code process.
readonly BACKUP_DIR="${HOME}/BACKUP/claude"
readonly PATH_COLOR=$'\e[96m'  # Light cyan.
readonly ID_COLOR=$'\e[37m'  # Light gray.
readonly TITLE_COLOR=$'\e[93m'  # Bright yellow.
readonly PROMPT_COLOR=$'\e[37m'  # Light gray.
readonly END_COLOR=$'\e[0m'

stdout_colored=0  # Set by main(): whether standard output takes colors.

fail() {
  echo "$*" >&2
  exit 1
}

usage() {
  echo "Usage: c [--delete] [<session-id-prefix> | <session-title-prefix>]"
  echo "       c --fork [<session>] <new-name>"
  echo "       c --list [<directory>]"
  echo "       c --move <new-path>"
  echo "       c --help"
}

# The comment block at the top of this file, its lines starting with "##", without the marks.
print_description() {
  awk 'FNR > 1 && !/^##/ { exit } /^##/ { sub(/^## ?/, ""); print }' "${BASH_SOURCE[0]}"
}

# Whether what goes to standard output now is colored: only on a terminal, as is the custom, and
# never under NO_COLOR (https://no-color.org) or on a terminal that declares itself dumb.
colors_wanted() {
  [[ -t 1 && -z "${NO_COLOR:-}" && "${TERM:-}" != dumb ]]
}

# The text in the color if standard output takes colors, for lines built before printing there.
colored() {  # <color> <text>
  if (( stdout_colored )); then
    printf '%s%s%s' "$1" "$2" "${END_COLOR}"
  else
    printf '%s' "$2"
  fi
}

# The directory holding this working directory's transcripts. Prints nothing if it cannot be
# derived, which is treated the same as having no sessions.
session_dir() {
  local windows_path
  windows_path="$(cygpath -w "${PWD}" 2>/dev/null)" || return 0
  [[ -n "${windows_path}" ]] || return 0
  printf '%s/%s\n' "${PROJECTS_DIR}" "$(printf '%s' "${windows_path}" | sed 's/[^A-Za-z0-9]/-/g')"
}

# Session ids for this working directory, most recently written first.
list_sessions() {
  local dir="$1"
  [[ -d "${dir}" ]] || return 0
  ls -t "${dir}"/*.jsonl 2>/dev/null | sed 's|.*/||; s|[.]jsonl$||'
}

# The latest /rename title of a session, or nothing. JSON escapes are left undecoded, so a title
# containing a quote or a backslash never matches, which only loses the shortcut.
session_title() {
  local dir="$1"
  local session="$2"
  grep -o '"type":"custom-title","customTitle":"[^"]*"' "${dir}/${session}.jsonl" 2>/dev/null \
      | tail -n 1 | sed 's/.*"customTitle":"//; s/"$//'
}

# The sessions among the arguments after the second whose /rename title is the second argument,
# or, if none is, whose id or title starts with it: an exact title wins, else a title that is a
# prefix of another one could never be named.
match_sessions() {
  local dir="$1"
  local name="$2"
  shift 2
  local session
  local title
  local exact=()
  local prefixed=()
  for session in "$@"; do
    title="$(session_title "${dir}" "${session}")"
    if [[ "${title}" == "${name}" ]]; then
      exact+=("${session}")
    elif [[ "${session}" == "${name}"* || "${title}" == "${name}"* ]]; then
      prefixed+=("${session}")
    fi
  done
  if (( ${#exact[@]} > 0 )); then
    printf '%s\n' "${exact[@]}"
  elif (( ${#prefixed[@]} > 0 )); then
    printf '%s\n' "${prefixed[@]}"
  fi
  return 0
}

# A human-readable line per session: id, time of last write, and the latest /rename title, or the
# opening prompt in quotes when the session has never been renamed. Only used when there is a
# choice to present, so its cost never falls on the common path. With "--all <projects-dir>"
# instead of a directory, every session there is described, newest first, each preceded by a
# line with its working directory in MSYS form; with a Windows path after it, only the sessions
# whose working directory is that one or lies below it. Directories, ids, titles and prompts are
# colored when the output goes to a terminal.
describe_sessions() {
  local colors=('' '' '' '' '')
  if colors_wanted; then
    colors=("${PATH_COLOR}" "${ID_COLOR}" "${TITLE_COLOR}" "${PROMPT_COLOR}" "${END_COLOR}")
  fi
  # Through cat, an MSYS program, since a Windows console interprets escape sequences only from a
  # program that enables that, which Python does not; and UTF-8 is what MSYS programs take.
  PYTHONIOENCODING=utf-8 python - "${colors[@]}" "$@" <<'END_OF_PYTHON' | cat
import glob, io, json, os, re, sys, time

def msys_path(path):
    path = re.sub(r'^([A-Za-z]):', lambda m: '/' + m.group(1).lower(), path)
    return path.replace('\\', '/')

def mangle(path):
    return re.sub('[^A-Za-z0-9]', '-', path)

path_color, id_color, title_color, prompt_color, end_color = sys.argv[1:6]
arguments = sys.argv[6:]
if arguments[0] == '--all':
    paths = glob.glob(os.path.join(arguments[1], '*', '*.jsonl'))
    paths.sort(key=os.path.getmtime, reverse=True)
    with_directory = True
    root = arguments[2] if len(arguments) > 2 else None
else:
    paths = [os.path.join(arguments[0], session + '.jsonl') for session in arguments[1:]]
    with_directory = False
    root = None

def is_listed(cwd, path):
    if root is None:
        return True
    if cwd is None:
        # Without a recorded directory there is only the mangled name, certain only when exact.
        return os.path.basename(os.path.dirname(path)).lower() == mangle(root).lower()
    cwd, top = cwd.lower(), root.lower().rstrip('\\')  # Compared as NTFS compares names.
    return cwd == top or cwd.startswith(top + '\\')

listed = 0
for path in paths:
    session = os.path.basename(path)[:-len('.jsonl')]
    # Each /rename appends a title record, so the last one wins and the whole file is read.
    title = None
    prompt = ''
    cwd = None
    try:
        with io.open(path, encoding='utf-8', errors='replace') as transcript:
            for line in transcript:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if cwd is None and isinstance(record.get('cwd'), str):
                    cwd = record['cwd']
                    if not is_listed(cwd, path):
                        break  # The rest of a transcript that is not listed is not needed.
                if record.get('type') == 'custom-title':
                    title = record.get('customTitle', '')
                    continue
                if (not prompt and record.get('type') == 'user'
                        and isinstance(record.get('message'), dict)):
                    content = record['message'].get('content')
                    if isinstance(content, list):
                        content = ' '.join(part.get('text', '') for part in content
                                if isinstance(part, dict))
                    if isinstance(content, str) and content.strip():
                        prompt = ' '.join(content.split())[:70]
    except IOError:
        pass
    if not is_listed(cwd, path):
        continue
    listed += 1
    when = time.strftime('%Y-%m-%d %H:%M', time.localtime(os.path.getmtime(path)))
    # Quotes tell an opening prompt apart from a title, which an argument can actually match.
    if title is not None:
        label = title_color + title + end_color
    else:
        label = prompt_color + '"%s"' % prompt + end_color
    if with_directory:
        # Without a recorded directory, the mangled transcript directory name is all there is.
        directory = msys_path(cwd) + '/' if cwd else os.path.basename(os.path.dirname(path))
        if listed > 1:
            print()
        print(path_color + directory + end_color)
    print('  %s  %s  %s' % (id_color + session + end_color, when, label))
if root is not None and not listed:
    sys.stderr.write('No session belongs to %s/ or below it.\n' % msys_path(root).rstrip('/'))
END_OF_PYTHON
}

# A line per running Claude Code process, or only for the one with the given session open; with
# --ids, only the ids of the sessions open. A roster entry outlives a crashed process, so it only
# counts while its pid still has the recorded start time.
running_sessions() {  # [--ids | session]
  local ids_only=0
  if [[ "${1:-}" == --ids ]]; then
    ids_only=1
    shift
  fi
  local session="${1:-}"
  python - "${ROSTER_DIR}" "${session}" "${ids_only}" <<'END_OF_PYTHON'
import ctypes, glob, io, json, os, sys

roster_dir, session, ids_only = sys.argv[1:4]
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
ERROR_INVALID_PARAMETER = 87  # What OpenProcess() reports for a pid that does not exist.
STILL_ACTIVE = 259

def is_running(pid, start):
    try:
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    except (ImportError, AttributeError, OSError):
        return True  # No Win32 API in this Python: trusting the entry is the safe side.
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.GetProcessTimes.argtypes = (
        (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4)
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)

    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ctypes.get_last_error() != ERROR_INVALID_PARAMETER
    try:
        code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) and code.value != STILL_ACTIVE:
            return False
        times = [wintypes.FILETIME() for _ in range(4)]
        if start is None or not kernel32.GetProcessTimes(
                handle, *[ctypes.byref(t) for t in times]):
            return True
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return str(created) == str(start)
    finally:
        kernel32.CloseHandle(handle)

for path in glob.glob(os.path.join(roster_dir, '*.json')):
    try:
        with io.open(path, encoding='utf-8') as file:
            entry = json.load(file)
    except (IOError, ValueError):
        continue  # Gone or half-written: its process is exiting or starting.
    pid = entry.get('pid')
    if (session and entry.get('sessionId') != session) or not isinstance(pid, int):
        continue
    if is_running(pid, entry.get('procStart')):
        if ids_only == '1':
            if isinstance(entry.get('sessionId'), str):
                print(entry['sessionId'])
            continue
        name = entry.get('name')
        print('Session %s%s is already running: pid %d, %s, %s.' % (
            entry.get('sessionId'), ' ("%s")' % name if name else '', pid,
            entry.get('cwd', 'unknown dir'), entry.get('status', 'unknown status')))
END_OF_PYTHON
}

# A line describing the running process which has a session open, or nothing.
live_session() {
  running_sessions "$1" | head -n 1
  return "${PIPESTATUS[0]}"
}

# Resumes a session unless a running process already has it open, since two writers would
# interleave their records in the one transcript.
resume_session() {
  local session="$1"
  local running
  if ! running="$(live_session "${session}")"; then
    echo "Unable to check whether session ${session} is already running." >&2
    return 1
  fi
  if [[ -n "${running}" ]]; then
    echo "${running}" >&2
    return 1
  fi
  start_claude --resume "${session}"
}

# The one session among the arguments after the second that the second names, as matched by
# match_sessions(); with none or several, a message instead and a failure.
find_session() {  # <dir> <name> <sessions of the directory...>
  local dir="$1"
  local name="$2"
  shift 2
  local matches=()
  local line
  while IFS= read -r line; do
    matches+=("${line}")
  done < <(match_sessions "${dir}" "${name}" "$@")
  case ${#matches[@]} in
    0)
      echo "No session in this directory has an id or a title starting with \"${name}\"." >&2
      return 1
      ;;
    1)
      echo "${matches[0]}"
      ;;
    *)
      echo "${#matches[@]} sessions in this directory match \"${name}\". Name one by id:" >&2
      echo >&2
      describe_sessions "${dir}" "${matches[@]}" >&2
      return 1
      ;;
  esac
}

# The one session among the arguments after the first that a running Claude Code process has
# open; with none or several, a message instead and a failure.
only_running_session() {  # <dir> <sessions of the directory...>
  local dir="$1"
  shift
  local running
  if ! running="$(running_sessions --ids)"; then
    echo "Unable to check for running Claude Code sessions." >&2
    return 1
  fi
  running="${running//$'\r'/}"  # Windows' Python ends its lines with CRLF.
  local session
  local open=()
  for session in "$@"; do
    if grep -q -x -F -e "${session}" <<< "${running}"; then
      open+=("${session}")
    fi
  done
  case ${#open[@]} in
    0)
      echo "No session of this directory is running. Name the one to fork:" \
          "c --fork <session> <new-name>" >&2
      return 1
      ;;
    1)
      echo "${open[0]}"
      ;;
    *)
      echo "${#open[@]} sessions of this directory are running. Name the one to fork by id:" >&2
      echo >&2
      describe_sessions "${dir}" "${open[@]}" >&2
      return 1
      ;;
  esac
}

# Starts a copy of a session under a new /rename title. The original is only read, so it may be
# running; the title must be one "c" can name later, so no other session here may have it.
fork_session() {  # <dir> <session> <new-name> <sessions of the directory...>
  local dir="$1"
  local session="$2"
  local name="$3"
  shift 3
  [[ -n "${name}" ]] || fail "The new title is empty."
  # session_title() leaves JSON escapes undecoded, so such a title could never be named.
  [[ "${name}" != *[\"\\]* ]] || fail "A title with a quote or a backslash could not be named."
  local other
  for other in "$@"; do
    [[ "$(session_title "${dir}" "${other}")" != "${name}" ]] \
        || fail "Session ${other} in this directory already has the title \"${name}\"."
  done
  start_claude --resume "${session}" --fork-session --name "${name}"
}

# Moves a session's transcript and per-session directories from ~/.claude to ~/BACKUP/claude and
# prints their new paths, the transcript's first. Every check runs before the first move, so
# anything unexpected - a running process, a symlink, a backup already there - fails cleanly.
delete_session() {
  local dir="$1"
  local session="$2"
  local transcript="${dir}/${session}.jsonl"
  local relative_dir="${dir#"${CLAUDE_DIR}"/}"

  [[ "${relative_dir}" != "${dir}" ]] || fail "${dir} is not under ${CLAUDE_DIR}."
  [[ -f "${transcript}" && ! -L "${transcript}" ]] || fail "${transcript} is not a regular file."
  [[ -d "${HOME}/BACKUP" ]] || fail "${HOME}/BACKUP does not exist."

  local running
  running="$(live_session "${session}")" \
      || fail "Unable to check whether session ${session} is running."
  [[ -z "${running}" ]] || fail "${running}"

  # Paths relative to ~/.claude, the transcript first, then the optional per-session directories:
  # the transcript's companion, the environment snapshot, and the file history for rewinds.
  local items=("${relative_dir}/${session}.jsonl")
  local candidate
  for candidate in "${relative_dir}/${session}" "session-env/${session}" \
      "file-history/${session}"; do
    [[ -e "${CLAUDE_DIR}/${candidate}" || -L "${CLAUDE_DIR}/${candidate}" ]] || continue
    [[ -d "${CLAUDE_DIR}/${candidate}" && ! -L "${CLAUDE_DIR}/${candidate}" ]] \
        || fail "${CLAUDE_DIR}/${candidate} is not a directory."
    items+=("${candidate}")
  done

  local item
  for item in "${items[@]}"; do
    [[ ! -e "${BACKUP_DIR}/${item}" && ! -L "${BACKUP_DIR}/${item}" ]] \
        || fail "${BACKUP_DIR}/${item} already exists."
  done

  local moved=()
  for item in "${items[@]}"; do
    if ! mkdir -p "$(dirname "${BACKUP_DIR}/${item}")" \
        || ! mv "${CLAUDE_DIR}/${item}" "${BACKUP_DIR}/${item}"; then
      echo "Unable to move ${CLAUDE_DIR}/${item}." >&2
      if (( ${#moved[@]} > 0 )); then
        echo "Already moved before the failure, so the session is now split:" >&2
        printf '  %s\n' "${moved[@]}" >&2
      fi
      exit 1
    fi
    moved+=("${BACKUP_DIR}/${item}")
    colored "${PATH_COLOR}" "${BACKUP_DIR}/${item}"
    echo
  done
}

# The transcript directories belonging to a directory tree, as "<source>\t<target>" lines with
# names relative to the projects directory: those whose transcripts record a working directory at
# or under the old path. The recorded path decides, not the mangled name, since mangling is not
# reversible - "C:\a\b-c" and the subdirectory "C:\a\b\c" both mangle to "C--a-b-c".
find_project_dirs() {
  local old_win="$1"
  local new_win="$2"
  python - "$(cygpath -w "${PROJECTS_DIR}")" "${old_win}" "${new_win}" <<'END_OF_PYTHON'
import glob, io, json, os, re, sys

projects, old, new = sys.argv[1:4]

def mangle(path):
    return re.sub('[^A-Za-z0-9]', '-', path)

def recorded_cwd(directory):
    for transcript in glob.glob(os.path.join(directory, '*.jsonl')):
        with io.open(transcript, encoding='utf-8', errors='replace') as file:
            for line in file:
                if '"cwd"' not in line:
                    continue
                try:
                    cwd = json.loads(line).get('cwd')
                except ValueError:
                    continue
                if isinstance(cwd, str):
                    return cwd
    return None

prefix = mangle(old)
for name in sorted(os.listdir(projects)):
    if not name.startswith(prefix) or not os.path.isdir(os.path.join(projects, name)):
        continue
    cwd = recorded_cwd(os.path.join(projects, name))
    if cwd is None:
        if name != prefix:
            continue  # No transcript says where it belongs; only an exact name is certain.
        cwd = old
    if cwd.lower() != old.lower() and not cwd.lower().startswith(old.lower() + '\\'):
        continue
    print('%s\t%s' % (name, mangle(new + cwd[len(old):])))
END_OF_PYTHON
}

# Rewrites the working directory recorded in a moved transcript directory, subagent transcripts
# included, so that the sessions describe where they now live. Nothing else in them is touched.
rewrite_cwd() {
  local dir="$1"
  local old_win="$2"
  local new_win="$3"
  python - "${dir}" "${old_win}" "${new_win}" <<'END_OF_PYTHON'
import glob, io, json, os, re, sys

directory, old, new = sys.argv[1:4]
# The path as it appears inside a JSON string, followed by its end or by a deeper component.
pattern = re.compile(r'("cwd":")' + re.escape(json.dumps(old)[1:-1]) + r'(?=["\\])', re.I)
replacement = r'\g<1>' + json.dumps(new)[1:-1].replace('\\', '\\\\')
for transcript in glob.glob(os.path.join(directory, '**', '*.jsonl'), recursive=True):
    with io.open(transcript, encoding='utf-8', newline='') as file:
        text = file.read()
    rewritten = pattern.sub(replacement, text)
    if rewritten != text:
        with io.open(transcript + '.tmp', 'w', encoding='utf-8', newline='') as file:
            file.write(rewritten)
        os.replace(transcript + '.tmp', transcript)
END_OF_PYTHON
}

# Points the records shared by all sessions at a moved directory: the folder entries in
# ~/.claude.json, keyed by the path in forward-slash form, and the "project" of each prompt in
# ~/.claude/history.jsonl. Both are rewritten whole, so the caller makes sure no Claude Code
# process runs; both are copied to the backup first.
fix_paths() {
  local old_win="$1"
  local new_win="$2"
  local backup
  backup="${BACKUP_DIR}/move-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "${backup}" || fail "Unable to create ${backup}."
  local file
  for file in "${HOME}/.claude.json" "${CLAUDE_DIR}/history.jsonl"; do
    [[ ! -f "${file}" ]] || cp -p "${file}" "${backup}/" || fail "Unable to back up ${file}."
  done

  python - "${HOME}/.claude.json" "${CLAUDE_DIR}/history.jsonl" "${old_win}" "${new_win}" \
      <<'END_OF_PYTHON' || fail "Unable to update ~/.claude.json or ~/.claude/history.jsonl."
import io, json, os, re, sys

config_path, history_path, old, new = sys.argv[1:5]

def write(path, text):
    with io.open(path + '.tmp', 'w', encoding='utf-8', newline='') as file:
        file.write(text)
    os.replace(path + '.tmp', path)

def moved(path):  # The new form of a Windows path at or under old, or None.
    if path.lower() == old.lower() or path.lower().startswith(old.lower() + '\\'):
        return new + path[len(old):]
    return None

if os.path.isfile(config_path):
    with io.open(config_path, encoding='utf-8', newline='') as file:
        text = file.read()
    config = json.loads(text)
    projects = config.get('projects')
    renamed = 0
    if isinstance(projects, dict):
        rebuilt = {}
        for key, value in projects.items():
            target = moved(key.replace('/', '\\'))
            target = target.replace('\\', '/') if target else None
            if target and target not in projects:
                rebuilt[target] = value
                renamed += 1
            else:
                if target:
                    print('  ~/.claude.json: kept %s, since %s already exists' % (key, target))
                rebuilt[key] = value
        config['projects'] = rebuilt
    if renamed:
        ending = '\n' if text.endswith('\n') else ''
        write(config_path, json.dumps(config, indent=2, ensure_ascii=False) + ending)
    print('  ~/.claude.json: %d folder entr%s renamed' % (renamed, 'y' if renamed == 1 else 'ies'))

if os.path.isfile(history_path):
    with io.open(history_path, encoding='utf-8', newline='') as file:
        text = file.read()
    pattern = re.compile(r'("project":")' + re.escape(json.dumps(old)[1:-1]) + r'(?=["\\])', re.I)
    rewritten, count = pattern.subn(
        lambda match: match.group(1) + json.dumps(new)[1:-1], text)
    if count:
        write(history_path, rewritten)
    print('  ~/.claude/history.jsonl: %d prompt%s updated' % (count, '' if count == 1 else 's'))
END_OF_PYTHON
  echo "  previous copies: $(colored "${PATH_COLOR}" "${backup}")"
}

# Renames a file or directory, going through a temporary name when the new name differs only in
# letter case: NTFS takes such a name for the old one, and mv would then see one file twice.
rename() {
  local from="$1"
  local to="$2"
  if [[ "${from,,}" == "${to,,}" ]]; then
    local temporary="${from}.c-move-$$"
    mv -- "${from}" "${temporary}" || return 1
    mv -- "${temporary}" "${to}" || { mv -- "${temporary}" "${from}"; return 1; }
  else
    mv -- "${from}" "${to}"
  fi
}

# Moves the current directory to a new path and its sessions along with it, then lists both
# paths and the sessions. Every check runs before the first change: nothing is moved while any
# Claude Code process runs, and no transcript directory is merged into an existing one.
move_directory() {
  local new_arg="$1"
  local running
  running="$(running_sessions)" || fail "Unable to check for running Claude Code sessions."
  if [[ -n "${running}" ]]; then
    echo "Claude Code is running; close every session first, since moving rewrites records" \
        "they all share:" >&2
    printf '  %s\n' "${running}" >&2
    return 1
  fi

  local old
  old="$(pwd -P)" || fail "Unable to resolve the current directory."
  [[ "${old}" != "/" && "${old}" != "${HOME}" && "${old}" != /[a-z] ]] \
      || fail "Refusing to move ${old}."

  local new
  case "${new_arg}" in
    /* | [A-Za-z]:*) new="$(cygpath -u "${new_arg}")" ;;
    *) new="$(dirname "${old}")/${new_arg}" ;;
  esac
  new="$(realpath -m -- "${new}")" || fail "Unable to resolve ${new_arg}."
  [[ "${new}" != "${old}" ]] || fail "${old} already has that name."
  # Paths compare without regard to case, as NTFS compares them.
  local case_only=0
  [[ "${new,,}" == "${old,,}" ]] && case_only=1
  (( case_only )) || [[ ! -e "${new}" && ! -L "${new}" ]] || fail "${new} already exists."
  [[ -d "$(dirname "${new}")" ]] || fail "$(dirname "${new}") does not exist."
  (( case_only )) || [[ "${new,,}/" != "${old,,}/"* ]] || fail "Cannot move ${old} into itself."

  local old_win new_win
  old_win="$(cygpath -w "${old}")" && new_win="$(cygpath -w "${new}")" \
      || fail "Unable to convert the paths to Windows form."

  local pairs=()
  local line
  if [[ -d "${PROJECTS_DIR}" ]]; then
    while IFS= read -r line; do
      pairs+=("${line}")
    done < <(find_project_dirs "${old_win}" "${new_win}" | tr -d '\r')
  fi

  local pair source target session
  for pair in "${pairs[@]+"${pairs[@]}"}"; do
    source="${pair%%$'\t'*}"
    target="${pair#*$'\t'}"
    [[ "${source,,}" == "${target,,}" || ! -e "${PROJECTS_DIR}/${target}" ]] \
        || fail "${PROJECTS_DIR}/${target} already exists."
  done

  rename "${old}" "${new}" \
      || fail "Unable to move ${old} - a program may have it open as its working directory."
  if (( case_only )); then
    echo "Renamed directory, letter case only:"
  else
    echo "Moved directory:"
  fi
  echo "  $(colored "${PATH_COLOR}" "${old}")"
  echo "  -> $(colored "${PATH_COLOR}" "${new}")"

  if (( ${#pairs[@]} == 0 )); then
    echo "No Claude Code sessions belonged to it."
  fi
  local sessions=()
  for pair in "${pairs[@]+"${pairs[@]}"}"; do
    source="${pair%%$'\t'*}"
    target="${pair#*$'\t'}"
    rename "${PROJECTS_DIR}/${source}" "${PROJECTS_DIR}/${target}" \
        || fail "Unable to move ${PROJECTS_DIR}/${source}; the directory itself has moved."
    rewrite_cwd "${PROJECTS_DIR}/${target}" "${old_win}" "${new_win}" \
        || fail "Unable to update the transcripts in ${PROJECTS_DIR}/${target}."
    sessions=()
    while IFS= read -r session; do
      sessions+=("${session}")
    done < <(list_sessions "${PROJECTS_DIR}/${target}")
    echo "Sessions moved from $(colored "${PATH_COLOR}" "${source}") to" \
        "$(colored "${PATH_COLOR}" "${target}"):"
    if (( ${#sessions[@]} > 0 )); then
      describe_sessions "${PROJECTS_DIR}/${target}" "${sessions[@]}"
    else
      echo "  (none - an empty transcript directory)"
    fi
  done

  echo "Shared records:"
  fix_paths "${old_win}" "${new_win}"
  echo "This shell still stands at the old path: cd $(colored "${PATH_COLOR}" "${new}")"
}

# Starts Claude Code, refusing under the child-session marker: everything started from a session
# inherits it, and a session started under it saves no transcript, saying so only at exit.
#
# Claude Code is started with a plain call rather than "exec". MSYS2 cannot really exec a native
# Windows binary: it spawns the program and keeps this shell alive as a proxy for its exit code, so
# the shell lingers for the whole session either way. After "exec" it lingers believing it has
# *become* the child, while its own parent has already gone - and that state upsets the runtime's
# subprocess bookkeeping, which prints "get_proc_lock: Couldn't acquire sync_proc_subproc" straight
# to the console, on top of whatever Claude Code has drawn there. An ordinary fork and wait is a
# state the runtime handles every day.
start_claude() {  # [claude-args...]
  if [[ -n "${CLAUDE_CODE_CHILD_SESSION:-}" \
      && -z "${CLAUDE_CODE_FORCE_SESSION_PERSISTENCE:-}" ]]; then
    echo "This shell carries Claude Code's child-session marker, inherited from session" \
        "${CLAUDE_CODE_SESSION_ID:-<unknown>} (pid ${CLAUDE_PID:-<unknown>}): a session started" \
        "here would save no transcript." >&2
    echo "Start from a terminal not opened under a Claude Code session, or set" \
        "CLAUDE_CODE_FORCE_SESSION_PERSISTENCE=1." >&2
    return 1
  fi
  claude "$@"
}

main() {
  if colors_wanted; then
    stdout_colored=1
  fi
  if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    (( $# == 1 )) || fail "Usage: c --help"
    usage
    echo
    print_description
    return
  fi
  if [[ ${1:-} == --list ]]; then
    (( $# == 1 || $# == 2 )) || fail "Usage: c --list [<directory>]"
    [[ -d "${PROJECTS_DIR}" ]] || return 0
    if (( $# == 1 )); then
      describe_sessions --all "${PROJECTS_DIR}"
      return
    fi
    # The directory need not exist: sessions outlive the directory they were started in.
    local root
    root="$(cygpath -a -w -- "$2")" && [[ -n "${root}" ]] \
        || fail "Unable to convert $2 to a Windows path."
    describe_sessions --all "${PROJECTS_DIR}" "${root}"
    return
  fi
  if [[ ${1:-} == --move ]]; then
    (( $# == 2 )) || fail "Usage: c --move <new-path>"
    move_directory "$2"
    return
  fi

  local dir
  dir="$(session_dir)"

  local sessions=()
  local line
  while IFS= read -r line; do
    sessions+=("${line}")
  done < <(list_sessions "${dir}")

  if [[ ${1:-} == --fork ]]; then
    shift
    (( $# == 1 || $# == 2 )) || fail "Usage: c --fork [<session>] <new-name>"
    local source
    if (( $# == 2 )); then
      source="$(find_session "${dir}" "$1" "${sessions[@]+"${sessions[@]}"}")" || return 1
    else
      source="$(only_running_session "${dir}" "${sessions[@]+"${sessions[@]}"}")" || return 1
    fi
    fork_session "${dir}" "${source}" "${@: -1}" "${sessions[@]+"${sessions[@]}"}"
    return
  fi

  # A session is always named by its exact /rename title or an unambiguous prefix of its id or
  # title; nothing is ever passed on to Claude Code, so a mistyped name cannot become a prompt.
  local deleting=0
  if [[ ${1:-} == --delete ]]; then
    deleting=1
    shift
  fi
  if (( $# > 1 || (deleting && $# == 0) )); then
    usage >&2
    return 1
  fi

  if (( $# == 1 )); then
    local session
    session="$(find_session "${dir}" "$1" "${sessions[@]+"${sessions[@]}"}")" || return 1
    if (( deleting )); then
      delete_session "${dir}" "${session}"
    else
      resume_session "${session}"
    fi
    return
  fi

  case ${#sessions[@]} in
    0) start_claude ;;
    1) resume_session "${sessions[0]}" ;;
    *)
      echo "${#sessions[@]} sessions in this directory. Resume one with \"c <session-id>\", or" \
          "move one to ~/BACKUP with \"c --delete <session-id>\":"
      echo
      describe_sessions "${dir}" "${sessions[@]}"
      return 1
      ;;
  esac
}

main "$@"
