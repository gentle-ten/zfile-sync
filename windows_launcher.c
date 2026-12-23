#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

// 路径与命令行容量按 UTF-16 字符计数，不是字节数。
#define PATH_CAPACITY 32768
#define COUNT_OF(value) (sizeof(value) / sizeof((value)[0]))

typedef struct {
    WCHAR path[PATH_CAPACITY];
    // 通过 Python Launcher 启动时需要额外传入 -3，直接运行解释器时不传。
    BOOL use_launcher;
} PythonCommand;

/*
 * 启动失败通过系统窗口说明，不依赖终端，也不在提示中输出本机路径或凭据。
 */
static void show_error(const WCHAR *message) {
    MessageBoxW(NULL, message, L"ZFile 代码同步", MB_OK | MB_ICONERROR);
}

static BOOL file_exists(const WCHAR *path) {
    DWORD attributes = GetFileAttributesW(path);
    return attributes != INVALID_FILE_ATTRIBUTES && !(attributes & FILE_ATTRIBUTE_DIRECTORY);
}

/*
 * 在容量检查之后拼接 Unicode 路径，不依赖额外的 C 运行库。
 */
static BOOL join_path(WCHAR *target, const WCHAR *directory, const WCHAR *name) {
    size_t length = (size_t)lstrlenW(directory);
    if (length == 0) {
        return FALSE;
    }
    BOOL separator_needed = directory[length - 1] != L'\\' && directory[length - 1] != L'/';
    if (length + lstrlenW(name) + (separator_needed ? 2 : 1) > PATH_CAPACITY) {
        return FALSE;
    }
    lstrcpyW(target, directory);
    if (separator_needed) {
        lstrcatW(target, L"\\");
    }
    lstrcatW(target, name);
    return TRUE;
}

/*
 * 全程使用 Unicode 路径；标准流指向空设备，后台进程不分配命令窗口。
 * 只禁止控制台窗口，不使用 SW_HIDE，以免连 Tk 主窗口一起隐藏。
 */
static BOOL run_python(const WCHAR *executable, const WCHAR *arguments,
                       const WCHAR *directory, DWORD *exit_code) {
    // 启动器单线程；大缓冲保留静态存储，避免引入 C 运行库的大栈探测函数。
    static WCHAR command[PATH_CAPACITY];
    if ((size_t)lstrlenW(executable) + lstrlenW(arguments) + 4 > COUNT_OF(command)) {
        return FALSE;
    }
    lstrcpyW(command, L"\"");
    lstrcatW(command, executable);
    lstrcatW(command, L"\" ");
    lstrcatW(command, arguments);

    SECURITY_ATTRIBUTES security = {sizeof(security), NULL, TRUE};
    HANDLE null_stream = CreateFileW(L"NUL", GENERIC_READ | GENERIC_WRITE,
                                    FILE_SHARE_READ | FILE_SHARE_WRITE,
                                    &security, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (null_stream == INVALID_HANDLE_VALUE) {
        return FALSE;
    }
    STARTUPINFOW *startup = HeapAlloc(GetProcessHeap(), HEAP_ZERO_MEMORY, sizeof(*startup));
    if (startup == NULL) {
        CloseHandle(null_stream);
        return FALSE;
    }
    startup->cb = sizeof(*startup);
    startup->dwFlags = STARTF_USESTDHANDLES;
    startup->hStdInput = startup->hStdOutput = startup->hStdError = null_stream;
    PROCESS_INFORMATION process;
    BOOL created = CreateProcessW(executable, command, NULL, NULL, TRUE, CREATE_NO_WINDOW,
                                  NULL, directory, startup, &process);
    HeapFree(GetProcessHeap(), 0, startup);
    CloseHandle(null_stream);
    if (!created) {
        return FALSE;
    }
    CloseHandle(process.hThread);
    BOOL finished = WaitForSingleObject(process.hProcess, INFINITE) == WAIT_OBJECT_0;
    BOOL read_code = finished && GetExitCodeProcess(process.hProcess, exit_code);
    CloseHandle(process.hProcess);
    return read_code;
}

/*
 * 先验证版本，避免找到旧版 Python 后静默退出；检查不创建窗口或读取配置。
 */
static BOOL try_python(const WCHAR *path, BOOL use_launcher, const WCHAR *directory,
                       PythonCommand *selected) {
    const WCHAR *check = use_launcher
        ? L"-3 -B -c \"import sys; sys.exit(sys.version_info < (3, 9))\""
        : L"-B -c \"import sys; sys.exit(sys.version_info < (3, 9))\"";
    DWORD exit_code;
    if (!file_exists(path) || !run_python(path, check, directory, &exit_code) || exit_code != 0) {
        return FALSE;
    }
    lstrcpyW(selected->path, path);
    selected->use_launcher = use_launcher;
    return TRUE;
}

/*
 * 没有把 Python 加到 PATH 时，按 Python 官方注册位置查找已有安装，不自动安装软件。
 * 用户安装优先，再检查系统的 64／32 位视图；注册表仅做只读访问。
 */
static BOOL find_registered_python(const WCHAR *directory, PythonCommand *selected) {
    const HKEY roots[] = {HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE, HKEY_LOCAL_MACHINE};
    const REGSAM views[] = {KEY_WOW64_64KEY, KEY_WOW64_64KEY, KEY_WOW64_32KEY};
    for (size_t location = 0; location < COUNT_OF(roots); ++location) {
        HKEY core;
        if (RegOpenKeyExW(roots[location], L"Software\\Python\\PythonCore", 0,
                         KEY_READ | views[location], &core) != ERROR_SUCCESS) {
            continue;
        }
        for (DWORD index = 0;; ++index) {
            WCHAR tag[256];
            DWORD tag_length = (DWORD)COUNT_OF(tag);
            LSTATUS status = RegEnumKeyExW(core, index, tag, &tag_length, NULL, NULL, NULL, NULL);
            if (status == ERROR_NO_MORE_ITEMS) {
                break;
            }
            if (status != ERROR_SUCCESS) {
                continue;
            }
            HKEY version;
            if (RegOpenKeyExW(core, tag, 0, KEY_READ | views[location], &version) != ERROR_SUCCESS) {
                continue;
            }
            static WCHAR path[PATH_CAPACITY];
            DWORD bytes = sizeof(path);
            BOOL found = RegGetValueW(version, L"InstallPath", L"WindowedExecutablePath",
                                      RRF_RT_REG_SZ, NULL, path, &bytes) == ERROR_SUCCESS;
            if (!found) {
                static WCHAR installation[PATH_CAPACITY];
                bytes = sizeof(installation);
                if (RegGetValueW(version, L"InstallPath", NULL, RRF_RT_REG_SZ,
                                 NULL, installation, &bytes) == ERROR_SUCCESS) {
                    found = join_path(path, installation, L"pythonw.exe");
                }
            }
            RegCloseKey(version);
            if (found && try_python(path, FALSE, directory, selected)) {
                RegCloseKey(core);
                return TRUE;
            }
        }
        RegCloseKey(core);
    }
    return FALSE;
}

/*
 * 优先使用已安装的窗口版 Python Launcher，继续支持一台电脑上的多个 Python 版本。
 */
static BOOL find_python(const WCHAR *directory, PythonCommand *selected) {
    const WCHAR *names[] = {L"pyw.exe", L"pythonw.exe"};
    for (size_t index = 0; index < COUNT_OF(names); ++index) {
        static WCHAR path[PATH_CAPACITY];
        DWORD length = SearchPathW(NULL, names[index], NULL, (DWORD)COUNT_OF(path), path, NULL);
        if (length > 0 && length < COUNT_OF(path) &&
            try_python(path, index == 0, directory, selected)) {
            return TRUE;
        }
    }
    return find_registered_python(directory, selected);
}

/*
 * EXE 与共用 Python 源码放在同一目录；正常关闭主窗口后，启动器随 Python 一起退出。
 */
static int launch_app(void) {
    static WCHAR directory[PATH_CAPACITY];
    DWORD length = GetModuleFileNameW(NULL, directory, (DWORD)COUNT_OF(directory));
    DWORD separator = length > 0 && length < COUNT_OF(directory) ? length : 0;
    while (separator > 0 && directory[separator - 1] != L'\\') {
        --separator;
    }
    if (separator == 0) {
        show_error(L"无法确定程序位置。请完整解压 Windows 发布包后重新打开。");
        return 1;
    }
    // 保留末尾分隔符，盘符根目录必须保持为 C:\，不能变成相对路径 C:。
    directory[separator] = L'\0';
    static WCHAR script[PATH_CAPACITY];
    if (!join_path(script, directory, L"sync_app.py") || !file_exists(script)) {
        show_error(L"没有找到程序文件。请完整解压 Windows 发布包，保持 EXE、assets、vendor 和所有 .py 文件在同一文件夹。");
        return 1;
    }
    static WCHAR runtime[PATH_CAPACITY];
    if (!join_path(runtime, directory, L"vendor\\windows\\PySide6\\__init__.py") || !file_exists(runtime)) {
        show_error(L"没有找到界面运行库。请保留完整的程序文件夹（包含 vendor 目录）后重新打开。");
        return 1;
    }
    static PythonCommand python;
    if (!find_python(directory, &python)) {
        show_error(L"未找到可用的 Python 3.9 或更高版本。\n\n请安装 Python 3.9+ 后重试；也可双击 Start Git Sync.cmd 查看诊断信息。");
        return 1;
    }
    DWORD exit_code;
    const WCHAR *arguments = python.use_launcher ? L"-3 -B \"sync_app.py\"" : L"-B \"sync_app.py\"";
    if (!run_python(python.path, arguments, directory, &exit_code) || exit_code != 0) {
        show_error(L"程序未能正常启动或退出。请确认已完整解压发布包。\n\n可双击 Start Git Sync.cmd 查看诊断信息。");
        return 1;
    }
    return 0;
}

/*
 * 使用 Win32 入口直接退出，避免生成 EXE 对 C 运行库初始化代码的依赖。
 */
void WINAPI launcher_entry(void) {
    ExitProcess((UINT)launch_app());
}
