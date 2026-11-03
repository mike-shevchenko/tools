#!/bin/bash
#
# Builds bash.exe from claude-bash.c with MSYS2's gcc and installs it into the folder given,
# ~/bin/claude-bash/ by default. Run in MSYS2. The folder must not be on PATH, where the program
# would shadow bash. See readme.md for the settings that make Claude Code use it.

set -o errexit -o nounset -o pipefail

readonly SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
readonly TMP_DIR="$(mktemp -d)"
trap 'rm -rf "${TMP_DIR}"' EXIT

fail() {
  echo "install.sh: $*" >&2
  exit 1
}

main() {
  local dest="${1:-${HOME}/bin/claude-bash}"
  local dlls

  gcc -O2 -Wall -Wextra -Werror -nostdlib -ffreestanding -fno-stack-protector -e start \
      -o "${TMP_DIR}/bash.exe" "${SRC_DIR}/claude-bash.c" -lkernel32
  # Linked to msys-2.0.dll, it would split its own command line as the MSYS2 runtime does.
  dlls="$(objdump -p "${TMP_DIR}/bash.exe" | sed -n 's/^.*DLL Name: //p')"
  if [[ "${dlls}" != "KERNEL32.dll" ]]; then
    fail "bash.exe imports ${dlls//$'\n'/ }, not KERNEL32.dll alone"
  fi

  mkdir -p "${dest}"
  # A running bash.exe cannot be overwritten, but it can be renamed.
  if [[ -e "${dest}/bash.exe" ]]; then
    rm -f "${dest}/bash.exe.old" 2>/dev/null || fail "cannot remove ${dest}/bash.exe.old"
    mv "${dest}/bash.exe" "${dest}/bash.exe.old"
  fi
  cp "${TMP_DIR}/bash.exe" "${dest}/bash.exe"
  echo "Installed $(cygpath -w "${dest}/bash.exe")"
}

main "$@"
