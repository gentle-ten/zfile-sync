// 独立版只运行包内的窗口和工作进程，共用同一个 libpython，不查找系统 Python。
#include <Python.h>
#include <mach-o/dyld.h>

static void check(PyStatus status) {
    if (PyStatus_Exception(status)) {
        Py_ExitStatusException(status);
    }
}

int main(int argc, char **argv) {
    char path[PATH_MAX], executable[PATH_MAX], resources[PATH_MAX];
    uint32_t size = sizeof path;
    if (_NSGetExecutablePath(path, &size) != 0 || !realpath(path, executable)) {
        return 1;
    }
    // Finder 可能从任意目录启动，先定位当前 .app，应用改名或移动后仍可用。
    strcpy(path, executable);
    *strrchr(path, '/') = '\0';
    if (chdir(path) != 0 || chdir("../Resources") != 0 || !getcwd(resources, sizeof resources)) {
        return 1;
    }

    // SyncWorker 通过 sys.executable 启动 worker.py。只识别包内这个入口，
    // 避免子进程再次打开窗口，也不把外部传入的任意脚本当成程序执行。
    char worker[PATH_MAX];
    if (!realpath("zfile_sync/services/worker.py", worker)) {
        return 1;
    }
    int background = argc > 1 && realpath(argv[argc - 1], path) && strcmp(path, worker) == 0;
    if (!background) {
        // Finder 不读取终端配置，为主进程和它启动的 Git 补充常用安装目录。
        const char *current = getenv("PATH");
        char *search = NULL;
        if (asprintf(&search, "/opt/homebrew/bin:/usr/local/bin:%s",
                     current && *current ? current : "/usr/bin:/bin") < 0) {
            return 1;
        }
        setenv("PATH", search, 1);
        free(search);
    }

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.site_import = 0;
    config.write_bytecode = 0;
    check(PyConfig_SetBytesString(&config, &config.executable, executable));
    check(PyConfig_SetBytesString(&config, &config.home, resources));
    check(PyConfig_SetString(&config, &config.stdio_encoding, L"utf-8"));
    // 隔离模式不读 PYTHONPATH。标准库和业务模块都固定在本应用的 Resources 中。
    // Python 初始化前 C 的默认区域设置无法格式化中文路径，直接拼接已解码的宽字符。
    const wchar_t suffix[] = L"/python312.zip";
    wchar_t archive[PATH_MAX + sizeof suffix / sizeof *suffix];
    wcscpy(archive, config.home);
    wcscat(archive, suffix);
    config.module_search_paths_set = 1;
    check(PyWideStringList_Append(&config.module_search_paths, archive));
    check(PyWideStringList_Append(&config.module_search_paths, config.home));
    char *entry = background ? worker : "sync_app.py";
    check(PyConfig_SetBytesArgv(&config, 1, &entry));
    check(PyConfig_SetBytesString(&config, &config.run_filename, entry));
    check(Py_InitializeFromConfig(&config));
    PyConfig_Clear(&config);
    return Py_RunMain();
}
