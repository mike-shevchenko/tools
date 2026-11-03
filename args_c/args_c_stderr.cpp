#include <cstdio>
#include <string>
#include <type_traits>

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

int main(int argc, char* argv[])
{
    fprintf(stderr, "Args count: %d\n", argc);
    fprintf(stderr, "argv[0]: %s\n", toString(argv[0]).c_str());
    fprintf(stderr, "{\n");

    for (int i = 1; i < argc; ++i)
        fprintf(stderr, "    %s\n", toString(argv[i]).c_str());

    fprintf(stderr, "}\n");

    return 0;
}
