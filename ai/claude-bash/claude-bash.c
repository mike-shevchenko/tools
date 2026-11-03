/*
 * claude-bash.c: a bash.exe for Claude Code on Windows, which starts Git for Windows' bash.exe
 * with the same arguments, quoted so that the MSYS2 runtime reads them back unchanged.
 *
 * Claude Code puts the arguments on the command line by the Microsoft C runtime's rules, which
 * double backslashes only where a double quote follows them. The MSYS2 runtime reads a
 * double-quoted argument by Cygwin's rules, which take every \\ in it as one backslash, so a
 * run of backslashes reached bash halved. This program splits its command line by the first
 * rules and quotes each argument again by the second.
 *
 * The bash.exe started is $CLAUDE_BASH_TARGET, else Git for Windows' default one. It is a
 * plain Windows program without the C runtime, entered at start(), importing kernel32.dll alone.
 */

/* Written with the help of Claude Opus 5.5. */

#include <windows.h>

#define TARGET_VAR L"CLAUDE_BASH_TARGET"

/* CreateProcessW() takes a command line of at most this many characters, its null included. */
#define MAX_COMMAND_LINE 32767

/* The MSYS2 runtime cuts a double-quoted argument to this many characters, as its glob of the
 * argument does, with no error. */
#define MAX_QUOTED_ARG 8186

static const WCHAR default_target[] = L"C:\\Program Files\\Git\\bin\\bash.exe";

static WCHAR target[MAX_PATH];
static WCHAR msg[MAX_PATH + 600];
static char msg_utf8[3 * (MAX_PATH + 600)];

/* The compiler may call these for structure copies and clearing. */
void *memset(void *d, int c, size_t n)
{
    unsigned char *p = d;
    while (n--)
        *p++ = (unsigned char)c;
    return d;
}

void *memcpy(void *d, const void *s, size_t n)
{
    unsigned char *p = d;
    const unsigned char *q = s;
    while (n--)
        *p++ = *q++;
    return d;
}

static size_t wlen(const WCHAR *s)
{
    const WCHAR *p = s;
    while (*p)
        p++;
    return p - s;
}

static WCHAR *put(WCHAR *p, const WCHAR *s)
{
    while (*s)
        *p++ = *s++;
    return p;
}

static WCHAR *put_num(WCHAR *p, size_t v)
{
    WCHAR d[20];
    int n = 0;
    do
        d[n++] = L'0' + v % 10;
    while (v /= 10);
    while (n)
        *p++ = d[--n];
    return p;
}

/* Prints the message ending at end to the standard error in UTF-8 and exits with 126, as bash
 * does for a command it cannot run. */
static void fail(WCHAR *end)
{
    DWORD n;
    int len;
    HANDLE err = GetStdHandle(STD_ERROR_HANDLE);

    *end = 0;
    len = WideCharToMultiByte(CP_UTF8, 0, msg, -1, msg_utf8, sizeof(msg_utf8), NULL, NULL);
    WriteFile(err, "claude-bash: ", 13, &n, NULL);
    if (len > 1)
        WriteFile(err, msg_utf8, len - 1, &n, NULL);
    WriteFile(err, "\r\n", 2, &n, NULL);
    ExitProcess(126);
}

/* Skips the program name, which the C runtime takes up to the next space or tab, or between
 * double quotes, with no escapes. */
static const WCHAR *skip_program(const WCHAR *s)
{
    if (*s == L'"') {
        for (s++; *s && *s != L'"'; s++)
            ;
        if (*s)
            s++;
    } else {
        while (*s && *s != L' ' && *s != L'\t')
            s++;
    }
    return s;
}

/* Reads the next argument from *ps into out by the C runtime's rules: backslashes are literal
 * unless a double quote follows them, where each pair gives one and an odd one makes the quote
 * literal; double quotes group spaces and tabs into the argument. Returns the end of what it
 * wrote, or NULL when no argument is left. */
static WCHAR *next_arg(const WCHAR **ps, WCHAR *out)
{
    const WCHAR *s = *ps;
    int quoted = 0;
    size_t n;

    while (*s == L' ' || *s == L'\t')
        s++;
    if (!*s)
        return NULL;
    while (*s && (quoted || (*s != L' ' && *s != L'\t'))) {
        if (*s == L'\\') {
            for (n = 0; *s == L'\\'; s++)
                n++;
            if (*s == L'"') {
                for (; n >= 2; n -= 2)
                    *out++ = L'\\';
                if (n) {
                    *out++ = L'"';
                    s++;
                }
            } else {
                while (n--)
                    *out++ = L'\\';
            }
        } else if (*s == L'"') {
            if (quoted && s[1] == L'"') {
                *out++ = L'"';
                s += 2;
            } else {
                quoted = !quoted;
                s++;
            }
        } else {
            *out++ = *s++;
        }
    }
    *ps = s;
    return out;
}

/* Appends argument [a, end) to out, quoted for the MSYS2 runtime: in a double-quoted argument
 * it takes \\ as a backslash and \" as a double quote, everything else literally, except in an
 * argument that starts with a drive letter and colon, where it leaves backslashes as they are;
 * so such an argument's letter goes before the quotes. */
static WCHAR *quote(WCHAR *out, const WCHAR *a, const WCHAR *end)
{
    *out++ = L' ';
    if (end - a >= 2 && ((a[0] | 0x20) >= L'a' && (a[0] | 0x20) <= L'z') && a[1] == L':')
        *out++ = *a++;
    *out++ = L'"';
    for (; a < end; a++) {
        if (*a == L'\\' || *a == L'"')
            *out++ = L'\\';
        *out++ = *a;
    }
    *out++ = L'"';
    return out;
}

void start(void)
{
    const WCHAR *cmd = GetCommandLineW(), *s = skip_program(cmd);
    size_t len = wlen(s), tlen;
    HANDLE heap = GetProcessHeap();
    WCHAR *arg, *end, *line, *out, *p;
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;
    DWORD code, error, n, flags = 0;

    tlen = GetEnvironmentVariableW(TARGET_VAR, target, MAX_PATH);
    if (tlen == 0 || tlen >= MAX_PATH) {
        memcpy(target, default_target, sizeof(default_target));
        tlen = wlen(target);
    }

    /* An argument comes back at most doubled, with a space, a letter and two quotes. */
    arg = HeapAlloc(heap, 0, (len + 1) * sizeof(WCHAR));
    line = HeapAlloc(heap, 0, (tlen + 3 + 6 * (len + 1)) * sizeof(WCHAR));
    if (!arg || !line)
        fail(put(msg, L"out of memory"));
    out = line;
    *out++ = L'"';
    memcpy(out, target, tlen * sizeof(WCHAR));
    out += tlen;
    *out++ = L'"';
    for (n = 1; (end = next_arg(&s, arg)) != NULL; n++) {
        if (end - arg > MAX_QUOTED_ARG) {
            p = put(msg, L"argument ");
            p = put_num(p, n);
            p = put(p, L" is ");
            p = put_num(p, end - arg);
            p = put(p, L" characters, but bash would get only the first ");
            fail(put_num(p, MAX_QUOTED_ARG));
        }
        out = quote(out, arg, end);
    }
    *out = 0;
    if (out - line >= MAX_COMMAND_LINE) {
        p = put(msg, L"the command line, quoted for bash, grows from ");
        p = put_num(p, wlen(cmd));
        p = put(p, L" to ");
        p = put_num(p, out - line);
        p = put(p, L" characters, over Windows' limit of ");
        fail(put_num(p, MAX_COMMAND_LINE - 1));
    }

    GetStartupInfoW(&si);
    si.lpTitle = NULL;
    si.lpReserved2 = NULL;
    si.cbReserved2 = 0;
    /* bash shares this program's console; with none to share, it would open one in a window. */
    if (!GetConsoleCP())
        flags |= CREATE_NO_WINDOW;
    if (!CreateProcessW(target, line, NULL, NULL, TRUE, flags, NULL, NULL, &si, &pi)) {
        error = GetLastError();
        p = put(put(put(msg, L"cannot start "), target), L": ");
        n = FormatMessageW(FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS, NULL,
            error, 0, p, 400, NULL);
        while (n && (p[n - 1] == L'\r' || p[n - 1] == L'\n' || p[n - 1] == L' '))
            n--;
        p = put(p + n, n ? L" (error " : L"error ");
        p = put_num(p, error);
        fail(put(p, n ? L")" : L""));
    }
    CloseHandle(pi.hThread);
    WaitForSingleObject(pi.hProcess, INFINITE);
    if (!GetExitCodeProcess(pi.hProcess, &code))
        code = 126;
    ExitProcess(code);
}
