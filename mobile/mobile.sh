#!/bin/bash

# Reach the phone's Termux sshd over the USB cable.
#
# "mount" mounts the phone's Termux home onto ~/mobile via sshfs; "ssh" opens a shell or runs a
# command there; "scp" copies files; "umount" tears it all down again. Every command first forwards
# a local port to the phone with adb, so nothing needs to be reachable over the network - the cable
# carries everything.
#
# No password is stored anywhere: ssh, scp and sshfs each ask for it when they need it.
#
# Several phones are told apart by profiles: ~/.mobilerc-<phone> holds the settings of one phone,
# ANDROID_SERIAL among them, and ~/.mobilerc the settings shared by all.
#
# Written with the help of Claude Opus 5.

set -o pipefail

fail()
{
    echo "ERROR: $1" >&2
    shift
    local LINE
    for LINE in "$@"; do
        echo "    ${LINE}" >&2
    done
    exit 1
}

fail_on_invalid_arguments()
{
    fail "Invalid arguments. Run with -h for help."
}

collapse_home_path()
{
    local PATH_TO_COLLAPSE="$1"
    if [[ "${PATH_TO_COLLAPSE}" == "${HOME}/"* ]]; then
        PATH_TO_COLLAPSE="~/${PATH_TO_COLLAPSE#"${HOME}/"}"
    fi
    echo "${PATH_TO_COLLAPSE}"
}

concat_args()
{
    local ARGS=""
    if [[ -n "$*" ]]; then
        local ARG
        for ARG in "$@"; do
            case "${ARG}" in
                "["*"]")
                    ARGS+="${ARG:1:-1} "
                    ;;
                *)
                    local ARG_ESCAPED
                    printf -v ARG_ESCAPED "%q " "${ARG}"
                    ARGS+="${ARG_ESCAPED//\\\*/*}"
                    ;;
            esac
        done
        ARGS="${ARGS%?}"
    fi
    echo "${ARGS}"
}

verbose()
{
    echo "+ $(concat_args "$@")"
    "$@"
}

is_cygwin()
{
    [[ "${OSTYPE}" == "cygwin" || "${OSTYPE}" == "msys" ]]
}

load_config_file()
{
    local FILE="$1"
    if is_cygwin; then
        FILE="$(cygpath -u "${FILE}")"
    fi
    local -i OPTIONAL=0
    if [[ "${FILE}" == \?* ]]; then
        OPTIONAL=1
        FILE="${FILE#?}"
    fi

    local FILE_PATH
    if [[ "${FILE}" == /* || "${FILE}" == ./* ]]; then
        FILE_PATH="${FILE}"
    else
        FILE_PATH="${HOME}/${FILE}"
    fi

    if [[ -f "${FILE_PATH}" ]]; then
        local LINE
        while IFS='' read -r LINE || [[ -n "${LINE}" ]]; do
            [[ -z "${LINE}" || "${LINE}" =~ ^[[:space:]]*# ]] && continue
            eval ": \${${LINE}}"
        done < "${FILE_PATH}"
    else
        (( OPTIONAL == 1 )) || fail "RC file not found: ${FILE_PATH}"
    fi
}

handle_help()
{
    if (( $# == 0 )) || [[ "$1" == "-h" || "$1" == "--help" ]]; then
        help_callback
        exit 0
    fi
}

readonly COMMANDS="mount umount ssh scp"

# The name of the phone's profile, or empty when no profile is in use.
PHONE=""

load_config()
{
    # The profile goes first: load_config_file() never overrides a variable that is already set.
    [[ -n "${PHONE}" ]] && load_config_file ".mobilerc-${PHONE}"
    load_config_file "${RC=?.mobilerc}"

    # Serial number of the phone, as "adb devices" lists it; adb reads it from the environment.
    # When empty, adb talks to the only phone connected.
    : ${ANDROID_SERIAL=""}
    [[ -n "${ANDROID_SERIAL}" ]] && export ANDROID_SERIAL

    : ${PORT=8022}  # Local port, forwarded to REMOTE_PORT on the phone. Unique per phone.
    : ${REMOTE_PORT=8022}  # Port Termux sshd listens on, on the phone.
    # Termux user; when empty, the phone is asked for it - see resolve_mobile_user.
    : ${MOBILE_USER=""}
    : ${TERMUX_PACKAGE="com.termux"}
    : ${MOBILE_HOST_PATH="/data/data/com.termux/files/home"}  # Termux home dir on the phone.
    : ${MNT_POINT="${HOME}/mobile${PHONE:+-${PHONE}}"}
    # Ssh key for the phone. It has to be named here: ssh offers only the six standard key names
    # (id_rsa, id_ed25519 and so on) by itself, so a key called anything else is never presented
    # and the server falls through to asking for a password. Ignored if the file is missing.
    : ${SSH_KEY="missing_SSH_KEY"}
    : ${SSHFS_WIN="/c/Program Files/SSHFS-Win/bin/sshfs.exe"}  # Used when sshfs is not on PATH.
    : ${CONNECT_TIMEOUT=5}  # Seconds to wait for the phone's ssh greeting before giving up.

    # The phone is reached through a port on this machine, and Termux regenerates its host key
    # whenever it is reinstalled, so pinning that key in known_hosts would only produce false
    # alarms.
    # NOTE: ssh spells the port "-p" and scp spells it "-P", hence the two arrays.
    COMMON_OPTIONS=(
        -o UserKnownHostsFile=/dev/null
        -o StrictHostKeyChecking=no
    )
    # IdentitiesOnly stops ssh offering every other key first: Termux's sshd closes the
    # connection after a few refusals, so unrelated keys can cost the login entirely.
    [[ -r "${SSH_KEY}" ]] && COMMON_OPTIONS+=(-i "${SSH_KEY}" -o IdentitiesOnly=yes)
    SSH_OPTIONS=(-p "${PORT}" "${COMMON_OPTIONS[@]}")
    SCP_OPTIONS=(-P "${PORT}" "${COMMON_OPTIONS[@]}")
}

help_callback()
{
    echo "Reach the phone's Termux sshd over USB."
    echo
    echo "Usage: $(basename "$0") [<phone>] <command> [args...]"
    echo
    echo "  mount           Forward the port and mount the phone onto ~/mobile[-<phone>]."
    echo "  umount          Unmount and remove the port forwarding."
    echo "  ssh             Forward the port and open a shell on the phone."
    echo "  ssh <command>   Run the command on the phone instead of opening a shell."
    echo "  scp <args...>   Copy files; a path starting with \":\" is on the phone."
    echo
    echo "<phone> names the profile ~/.mobilerc-<phone>. Without it, the profile whose"
    echo "ANDROID_SERIAL is the serial of the only phone connected is used, if there is one;"
    echo "otherwise just ~/.mobilerc."
    echo
    echo "Examples:"
    echo "  $(basename "$0") ssh uname -a"
    echo "  $(basename "$0") my_phone mount"
    echo "  $(basename "$0") scp notes.txt :storage/shared/Documents/"
    echo "  $(basename "$0") scp -r :storage/shared/DCIM/Camera ."
    echo
    echo "A profile ~/.mobilerc-<phone>, for example:"
    echo "  ANDROID_SERIAL=<serial>"
    echo "  SSH_KEY=\$HOME/.ssh/mobile_my_phone"
    echo "  PORT=8023"
    echo
    echo "Settings shared by all phones go to ~/.mobilerc; a profile overrides them."
}

# Choose the phone's profile: the one named, or the one matching the only phone connected.
select_phone() # [<phone>]
{
    if [[ -n "$1" ]]; then
        [[ -f "${HOME}/.mobilerc-$1" ]] \
            || fail "No profile for phone \"$1\": ~/.mobilerc-$1 does not exist."
        PHONE="$1"
        return 0
    fi

    local SERIAL="${ANDROID_SERIAL-}"
    if [[ -z "${SERIAL}" ]]; then
        local -a SERIALS
        SERIALS=($(adb devices 2>/dev/null | tr -d '\r' \
            | awk 'NR > 1 && $2 == "device" {print $1}'))
        # With no phone connected, the commands that need one report it themselves.
        (( ${#SERIALS[@]} == 0 )) && return 0
        if (( ${#SERIALS[@]} > 1 )); then
            fail "Several phones are connected: ${SERIALS[*]}." \
                "Name one: $(basename "$0") <phone> <command>, with ~/.mobilerc-<phone> holding" \
                "its ANDROID_SERIAL."
        fi
        SERIAL="${SERIALS[0]}"
    fi

    local PROFILE
    for PROFILE in "${HOME}"/.mobilerc-*; do
        if [[ -f "${PROFILE}" ]] && grep -qx "ANDROID_SERIAL=${SERIAL}" "${PROFILE}"; then
            PHONE="${PROFILE##*/.mobilerc-}"
            return 0
        fi
    done
}

# Android names an app's user after its uid, and the phone can resolve that name itself, so there
# is no need to make the caller look it up or to reproduce the uid arithmetic here.
resolve_mobile_user()
{
    [[ -n "${MOBILE_USER}" ]] && return 0

    local -r PACKAGE_LINE="$(adb shell pm list packages -U 2>/dev/null | tr -d '\r' \
        | grep "^package:${TERMUX_PACKAGE} ")"
    local -r TERMUX_UID="${PACKAGE_LINE##*uid:}"

    if [[ -n "${TERMUX_UID}" ]]; then
        MOBILE_USER="$(adb shell id -un "${TERMUX_UID}" 2>/dev/null | tr -d '\r')"
    fi

    if [[ -z "${MOBILE_USER}" ]]; then
        fail "Unable to ask the phone which user ${TERMUX_PACKAGE} runs as." \
            "Set MOBILE_USER in ~/.mobilerc to whatever \"whoami\" prints in Termux."
    fi
}

# Make the phone's sshd reachable as localhost:PORT. Everything below depends on this.
forward_port()
{
    local -r STATE="$(adb get-state 2>/dev/null)"
    if [[ "${STATE}" != "device" ]]; then
        fail "adb reports no device (state: ${STATE:-none})." \
            "Connect the phone by USB and accept the debugging prompt on its screen."
    fi

    verbose adb forward "tcp:${PORT}" "tcp:${REMOTE_PORT}" >/dev/null \
        || fail "Unable to forward the port, see the error message above."

    resolve_mobile_user
    check_sshd
}

# adb accepts connections on the forwarded port whether or not anything listens at the far end, so
# a stopped sshd turns into a silent hang rather than a refusal - and with "-o reconnect" sshfs
# then retries forever. Reading the greeting first turns that into an immediate, explicit failure.
check_sshd()
{
    local -r BANNER="$(timeout "${CONNECT_TIMEOUT}" bash -c \
        "exec 3<>/dev/tcp/127.0.0.1/${PORT} && head -c 4 <&3" 2>/dev/null)"

    if [[ "${BANNER}" != "SSH-" ]]; then
        fail "Nothing is answering ssh on localhost:${PORT}." \
            "Start the server in Termux on the phone by running: sshd"
    fi
}

# A WinFsp mount does not appear in the MSYS mount table, and every path here reports the same
# device number, so neither of the usual tests works. What does hold is that WinFsp creates the
# mount point when mounting and removes it when the mount ends, so its presence is the signal.
is_mounted()
{
    mount | grep -q " on ${MNT_POINT} " && return 0
    [[ -e "${MNT_POINT}" ]]
}

# There is no umount for these on Windows: MSYS's umount rejects a WinFsp mount as an invalid
# argument, and SSHFS-Win ships no fusermount. Ending the sshfs process that serves the mount is
# how it is undone, and WinFsp then drops the mount point by itself.
unmount_mobile()
{
    is_mounted || return 0

    if command -v fusermount >/dev/null; then
        verbose fusermount -u "${MNT_POINT}" && return 0
    fi

    local -r WIN_MNT="$(is_cygwin && cygpath -m "${MNT_POINT}" || echo "${MNT_POINT}")"
    local -r PS_CMD="Get-CimInstance Win32_Process -Filter \"Name='sshfs.exe'\" \
| Where-Object { \$_.CommandLine -like '*${WIN_MNT}*' } \
| ForEach-Object { Stop-Process -Id \$_.ProcessId -Force }"

    verbose powershell.exe -NoProfile -Command "${PS_CMD}" \
        || fail "Unable to unmount $(collapse_home_path "${MNT_POINT}")."

    # WinFsp needs a moment to withdraw the mount point.
    local -i I
    for (( I = 0; I < 10; I++ )); do
        [[ -e "${MNT_POINT}" ]] || break
        sleep 0.5
    done

    echo "Unmounted $(collapse_home_path "${MNT_POINT}")"
}

do_ssh() # [command [args...]]
{
    forward_port

    # Ssh reparses the command at the far end, so the args are escaped the way linux-tool does it:
    # concat_args() quotes everything except "*" and args wrapped in square brackets, which lets
    # constructs like '[&&]' or '[>]' through. With no command at all, ssh opens a login shell.
    local -r ARGS="$(concat_args "$@")"

    verbose ssh "${SSH_OPTIONS[@]}" "${MOBILE_USER}@localhost" ${ARGS:+"${ARGS}"}
}

do_scp() # [options...] source... target
{
    (( $# >= 2 )) || fail "scp needs at least a source and a target."

    forward_port

    # An argument starting with ":" is a path on the phone - the same notation scp already uses for
    # a remote, minus the host, which is filled in here so that it never has to be typed.
    local -a ARGS=()
    local ARG
    for ARG in "$@"; do
        if [[ "${ARG}" == :* ]]; then
            ARGS+=("${MOBILE_USER}@localhost${ARG}")
        else
            ARGS+=("${ARG}")
        fi
    done

    # MSYS rewrites arguments that look like paths, which would mangle "user@localhost:/sdcard/..."
    # into a Windows path. Only scp sees this, and only for this call.
    MSYS2_ARG_CONV_EXCL='*' verbose scp "${SCP_OPTIONS[@]}" "${ARGS[@]}"
}

do_mount()
{
    forward_port

    # SSHFS-Win does not add itself to PATH, so fall back to where it installs.
    local SSHFS
    if command -v sshfs >/dev/null; then
        SSHFS=sshfs
    elif [[ -x "${SSHFS_WIN}" ]]; then
        SSHFS="${SSHFS_WIN}"
    else
        fail "sshfs is not installed." \
            "On Windows it is part of SSHFS-Win, which also brings in the WinFsp driver:" \
            "    winget install WinFsp.WinFsp SSHFS-Win.SSHFS-Win"
    fi

    if is_mounted; then
        echo "Already mounted: $(collapse_home_path "${MNT_POINT}")"
        return 0
    fi

    # SSHFS-Win's sshfs is a cygwin build with its own idea of the filesystem root, so an MSYS path
    # such as /c/Users/... means nothing to it; hand it the drive-letter form instead. The mount
    # itself is made by WinFsp at the Windows level, so the result is visible here as ~/mobile.
    local MOUNT_ARG="${MNT_POINT}"
    is_cygwin && MOUNT_ARG="$(cygpath -m "${MNT_POINT}")"

    # sshfs has no "-i": ssh settings reach it only through "-o", so its options are built here
    # instead of reusing SSH_OPTIONS, and the key path needs the drive-letter form as well.
    local -a SSHFS_OPTIONS=(
        -p "${PORT}"
        -o UserKnownHostsFile=/dev/null
        -o StrictHostKeyChecking=no
        -o reconnect
    )
    if [[ -r "${SSH_KEY}" ]]; then
        local KEY="${SSH_KEY}"
        is_cygwin && KEY="$(cygpath -m "${SSH_KEY}")"
        SSHFS_OPTIONS+=(-o "IdentityFile=${KEY}" -o IdentitiesOnly=yes)
    fi

    # Without these the mount comes up owned by nobody and even root cannot list it; mapping the
    # remote user onto the current one is what makes it readable.
    SSHFS_OPTIONS+=(-o idmap=user -o uid=-1 -o gid=-1)

    [[ -d "$(dirname "${MNT_POINT}")" ]] || verbose mkdir -p "$(dirname "${MNT_POINT}")"

    # sshfs runs "ssh" from PATH, and an MSYS ssh cannot hand its file descriptors to this cygwin
    # sshfs - that shows up as "dup() in/out/err failed". Putting SSHFS-Win's own bin first makes
    # it pick the matching ssh.
    MSYS2_ARG_CONV_EXCL='*' PATH="$(dirname "${SSHFS_WIN}"):${PATH}" verbose "${SSHFS}" \
        "${MOBILE_USER}@localhost:${MOBILE_HOST_PATH}" "${MOUNT_ARG}" \
        "${SSHFS_OPTIONS[@]}" \
        || fail "Unable to mount, see the error message above."

    echo "Mounted the phone onto $(collapse_home_path "${MNT_POINT}")"
}

do_umount()
{
    # Unmount first: the mount runs over the forwarded port, so removing the forwarding beforehand
    # would leave it hung rather than merely stale.
    unmount_mobile

    if [[ "$(adb get-state 2>/dev/null)" != "device" ]]; then
        echo "adb reports no device, so no forwarding of its ports is left to remove."
        return 0
    fi

    if ! adb forward --list 2>/dev/null | grep -q " tcp:${PORT} "; then
        echo "Port ${PORT} is not forwarded, nothing to do."
        return 0
    fi

    verbose adb forward --remove "tcp:${PORT}" \
        || fail "Unable to remove the forwarding, see the error message above."
}

main()
{
    # Prints help_callback() and exits for no arguments, "-h" and "--help".
    handle_help "$@"

    # A first argument that is not a command names the phone.
    local PHONE_ARG=""
    if [[ " ${COMMANDS} " != *" $1 "* ]]; then
        PHONE_ARG="$1"
        shift
        (( $# > 0 )) || fail_on_invalid_arguments
    fi
    select_phone "${PHONE_ARG}"
    load_config

    local -r COMMAND="$1"
    shift  # Safe: there is at least one argument left, checked above or by handle_help().

    # Only "ssh" and "scp" take further arguments, which they pass on.
    case "${COMMAND}" in
        mount) (( $# == 0 )) || fail_on_invalid_arguments; do_mount;;
        umount) (( $# == 0 )) || fail_on_invalid_arguments; do_umount;;
        ssh) do_ssh "$@";;
        scp) do_scp "$@";;
        *) fail_on_invalid_arguments;;
    esac
}

main "$@"
