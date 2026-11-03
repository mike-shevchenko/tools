#include <cstdio>
#include <string>
#include <type_traits>
#include <iostream>

#define NOMINMAX //< Needed to prevent windows.h define macros min() and max().
#include <windows.h>
#include <codecvt>

template<typename... Args>
static std::string format(const std::string& formatStr, Args... args)
{
    const size_t size = snprintf(nullptr, 0, formatStr.c_str(), args...) + /* space for '\0' */ 1;
    if (size < 0)
        return formatStr; //< No better way to handle out-of-memory-like errors.
    std::string result(size, '\0');
    snprintf(&result[0], size, formatStr.c_str(), args...);
    result.resize(size - /* trailing '\0' */ 1);
    return result;
}

static bool isAsciiPrintable(int c)
{
    return c >= 32 && c <= 126;
}

template<int sizeOfChar> struct HexFormatString {};
template<> struct HexFormatString<1> { static constexpr const char* value = "%02X"; };
template<> struct HexFormatString<2> { static constexpr const char* value = "%04X"; };
template<> struct HexFormatString<4> { static constexpr const char* value = "%08X"; };

template<typename Char>
static std::string hexFormatString()
{
    return HexFormatString<sizeof(Char)>::value;
}

template<typename Char>
using Unsigned = typename std::make_unsigned<Char>::type;

static std::string toString(const char* s)
{
    std::string result;
    if (s == nullptr)
    {
        result = "null";
    }
    else
    {
        result = "\"";
        for (const char* p = s; *p != '\0'; ++p)
        {
            if (*p == '\\' || *p == '"')
                (result += '\\') += (char) *p;
            else if (*p == '\n')
                result += "\\n";
            else if (*p == '\t')
                result += "\\t";
            else if (!isAsciiPrintable(*p))
                result += format("\\x" + hexFormatString<char>() + "\"\"", (Unsigned<char>) *p);
            else
                result += (char) *p;
        }
        result += "\"";
    }
    return result;
}

std::string getWindowsCommandLine()
{
    const LPWSTR commandLine = GetCommandLineW();
    return std::wstring_convert<std::codecvt_utf8<wchar_t>, wchar_t>().to_bytes(commandLine);
}

int main(int argc, char* argv[])
{
    std::string commandLine = getWindowsCommandLine();
    printf("Command line: %s\n", toString(commandLine.c_str()).c_str());

    static const std::string exeName = "\"C:\\Program Files\\WinMerge\\Commands\\jq\\jq.exe\"";

    const auto p = commandLine.find(exeName);
    if (p == std::string::npos)
    {
        std::cerr << "Unable to find " << exeName << " in the command line.\n";
        exit(1);
    }

    commandLine.replace(p, exeName.size(), "C:\\Progra~1\\WinMerge\\Commands\\jq\\jq_orig.exe -S");

    printf("CommandLine to execute: %s\n", toString(commandLine.c_str()).c_str());

    return system(commandLine.c_str());
}
