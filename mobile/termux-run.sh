#!/data/data/com.termux/files/usr/bin/sh

# Run a command inside Termux on the phone, from a PC over adb, without sshd.
#
# Lives in the Termux home dir as ~/.termux-run.sh. "adb shell run-as com.termux" gives Termux's
# user but not its environment - no PATH to its programs, no HOME, no termux-exec preload - so pkg,
# apt and most scripts fail there. This sets up what the Termux app itself would, then runs the
# command in Termux's bash. run-as works only with a debuggable Termux, such as the GitHub builds.

if [ $# -ne 1 ] || [ "$1" = "-h" ] || [ "$1" = "--help" ]; then
  cat <<'EOF'
Run a command inside Termux on the phone, from a PC over adb, without sshd.

Usage, on the PC:
  adb shell 'run-as com.termux files/home/.termux-run.sh "<command>"'

The command is one argument, run by Termux's bash in the Termux home dir, with the environment
the Termux app would give it: PREFIX, HOME, PATH, TMPDIR, LANG and the termux-exec preload.

Examples:
  adb shell 'run-as com.termux files/home/.termux-run.sh "pkg upgrade -y"'
  adb shell 'run-as com.termux files/home/.termux-run.sh "node --version; whoami"'

Installing it, on the PC:
  adb push termux-run.sh /data/local/tmp/
  adb shell 'run-as com.termux cp /data/local/tmp/termux-run.sh files/home/.termux-run.sh'
  adb shell 'run-as com.termux chmod 700 files/home/.termux-run.sh'
  adb shell rm /data/local/tmp/termux-run.sh
EOF
  [ $# -eq 1 ] && exit 0
  exit 2
fi

export PREFIX=/data/data/com.termux/files/usr
export HOME=/data/data/com.termux/files/home
export PATH="${PREFIX}/bin"
export TMPDIR="${PREFIX}/tmp"
export LANG=en_US.UTF-8
export TERM=xterm-256color
export SHELL="${PREFIX}/bin/bash"
# No terminal to answer questions: apt must take the defaults.
export DEBIAN_FRONTEND=noninteractive

# Termux runs every program with its termux-exec library preloaded, which makes "#!/usr/bin/..."
# scripts work; the library's name changed between termux-exec versions.
for lib in libtermux-exec-ld-preload.so libtermux-exec.so; do
  if [ -f "${PREFIX}/lib/${lib}" ]; then
    export LD_PRELOAD="${PREFIX}/lib/${lib}"
    break
  fi
done

cd "${HOME}" || exit 1
exec "${PREFIX}/bin/bash" -c "$1"
