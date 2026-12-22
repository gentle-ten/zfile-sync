// macOS 原生启动器：用当前 SDK 链接，把 Python/Tk 嵌进同一进程。
// macOS 只给新 SDK 构建的程序新版窗口外观（macOS 27 的新红绿灯），
// 直接 exec 解释器会让主程序变成 SDK 15 的 Python，窗口退回旧样式。

#include <dlfcn.h>
#include <glob.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

typedef void (*py_init_fn)(void);
typedef int (*py_run_fn)(const char *);
typedef void (*py_finalize_fn)(void);

typedef struct {
    char bin[PATH_MAX];
    char prefix[PATH_MAX];
} Interpreter;

static void show_alert(const char *message) {
    char command[1024];
    snprintf(command, sizeof command,
             "/usr/bin/osascript -e 'display alert \"ZFile 代码同步无法启动\" message \"%s\" as critical' "
             ">/dev/null 2>&1", message);
    system(command);
}

static void fail(const char *message) {
    show_alert(message);
    exit(1);
}

static void dirname_in_place(char *path) {
    char *slash = strrchr(path, '/');
    if (slash && slash != path) {
        *slash = '\0';
    }
}

// 应用包内的可执行文件在 <工具目录>/<应用>.app/Contents/MacOS/ 下。
static int resolve_tool_dir(char *out, size_t size) {
    char executable[PATH_MAX];
    uint32_t length = sizeof executable;
    if (_NSGetExecutablePath(executable, &length) != 0) {
        return 0;
    }
    char resolved[PATH_MAX];
    if (realpath(executable, resolved) == NULL) {
        return 0;
    }
    dirname_in_place(resolved);  // 去掉可执行文件名
    dirname_in_place(resolved);  // 去掉 MacOS
    dirname_in_place(resolved);  // 去掉 Contents
    dirname_in_place(resolved);  // 去掉 .app，得到工具目录
    snprintf(out, size, "%s", resolved);
    return 1;
}

static int collect_prefix(const char *bin, Interpreter *list, int count) {
    if (bin == NULL || access(bin, X_OK) != 0) {
        return count;
    }
    char resolved[PATH_MAX];
    if (realpath(bin, resolved) == NULL) {
        return count;
    }
    const char *name = strrchr(resolved, '/');
    name = name ? name + 1 : resolved;
    if (strncmp(name, "python3", 7) != 0) {
        return count;
    }
    char prefix[PATH_MAX];
    snprintf(prefix, sizeof prefix, "%s", resolved);
    dirname_in_place(prefix);  // 去掉可执行文件名
    dirname_in_place(prefix);  // 去掉 bin
    for (int index = 0; index < count; index++) {
        if (strcmp(list[index].prefix, prefix) == 0) {
            return count;
        }
    }
    if (count >= 8) {
        return count;
    }
    snprintf(list[count].bin, sizeof list[count].bin, "%s", resolved);
    snprintf(list[count].prefix, sizeof list[count].prefix, "%s", prefix);
    return count + 1;
}

static int embeddable_library(const char *prefix, char *out, size_t size) {
    char pattern[PATH_MAX];
    snprintf(pattern, sizeof pattern, "%s/lib/libpython3.*.dylib", prefix);
    glob_t matches;
    int status = glob(pattern, 0, NULL, &matches);
    if (status == 0 && matches.gl_pathc > 0) {
        snprintf(out, size, "%s", matches.gl_pathv[0]);
        globfree(&matches);
        return 1;
    }
    if (status == 0) {
        globfree(&matches);
    }
    // python.org／Homebrew 的框架构建把解释器放在框架根目录的 Python 文件里。
    char framework[PATH_MAX];
    snprintf(framework, sizeof framework, "%s/Python", prefix);
    if (access(framework, R_OK) == 0) {
        snprintf(out, size, "%s", framework);
        return 1;
    }
    return 0;
}

static int tkinter_module_exists(const char *prefix) {
    char pattern[PATH_MAX];
    snprintf(pattern, sizeof pattern, "%s/lib/python3.*/lib-dynload/_tkinter*.so", prefix);
    glob_t matches;
    if (glob(pattern, 0, NULL, &matches) != 0) {
        return 0;
    }
    int found = matches.gl_pathc > 0;
    globfree(&matches);
    return found;
}

static void export_tk_paths(const char *prefix) {
    static const char *const tcl_dirs[] = {"lib/tcl9.0", "lib/tcl8.6"};
    static const char *const tk_dirs[] = {"lib/tk9.0", "lib/tk8.6"};
    char path[PATH_MAX];
    for (size_t index = 0; index < sizeof tcl_dirs / sizeof tcl_dirs[0]; index++) {
        snprintf(path, sizeof path, "%s/%s/init.tcl", prefix, tcl_dirs[index]);
        if (access(path, R_OK) == 0) {
            snprintf(path, sizeof path, "%s/%s", prefix, tcl_dirs[index]);
            setenv("TCL_LIBRARY", path, 1);
            break;
        }
    }
    for (size_t index = 0; index < sizeof tk_dirs / sizeof tk_dirs[0]; index++) {
        snprintf(path, sizeof path, "%s/%s/tk.tcl", prefix, tk_dirs[index]);
        if (access(path, R_OK) == 0) {
            snprintf(path, sizeof path, "%s/%s", prefix, tk_dirs[index]);
            setenv("TK_LIBRARY", path, 1);
            break;
        }
    }
}

static const char *BOOTSTRAP =
    "import os, runpy, sys\n"
    "sys.dont_write_bytecode = True\n"
    "entry = os.environ.pop('ZF_ENTRY')\n"
    "tool = os.environ.pop('ZF_TOOL_DIR')\n"
    "python = os.environ.pop('ZF_PYTHON', '')\n"
    "if python and os.path.exists(python):\n"
    "    sys.executable = python\n"
    "    if hasattr(sys, '_base_executable'):\n"
    "        sys._base_executable = python\n"
    "sys.path.insert(0, tool)\n"
    "sys.path.insert(0, os.path.dirname(entry))\n"
    "sys.argv = [entry]\n"
    "try:\n"
    "    runpy.run_path(entry, run_name='__main__')\n"
    "except SystemExit:\n"
    "    pass\n";

static int run_embedded(const Interpreter *item, const char *entry, const char *tool_dir) {
    char library[PATH_MAX];
    if (!embeddable_library(item->prefix, library, sizeof library)) {
        return 0;
    }
    if (!tkinter_module_exists(item->prefix)) {
        return 0;
    }
    // 独立构建需要 PYTHONHOME 指回自身前缀；框架构建由框架路径自行定位标准库。
    char libpython[PATH_MAX];
    snprintf(libpython, sizeof libpython, "%s/lib/", item->prefix);
    if (strncmp(library, libpython, strlen(libpython)) == 0) {
        setenv("PYTHONHOME", item->prefix, 1);
    } else {
        unsetenv("PYTHONHOME");
    }
    unsetenv("TCL_LIBRARY");
    unsetenv("TK_LIBRARY");
    export_tk_paths(item->prefix);
    void *handle = dlopen(library, RTLD_NOW | RTLD_GLOBAL);
    if (handle == NULL) {
        return 0;
    }
    py_init_fn initialize = (py_init_fn)dlsym(handle, "Py_Initialize");
    py_run_fn run = (py_run_fn)dlsym(handle, "PyRun_SimpleString");
    py_finalize_fn finalize = (py_finalize_fn)dlsym(handle, "Py_Finalize");
    if (initialize == NULL || run == NULL || finalize == NULL) {
        return 0;
    }
    // os.environ 在 Py_Initialize 时从进程环境生成快照，必须先写入再初始化。
    // 嵌入后 sys.executable 默认指向启动器本身，后台同步子进程会启动错程序。
    setenv("ZF_ENTRY", entry, 1);
    setenv("ZF_TOOL_DIR", tool_dir, 1);
    setenv("ZF_PYTHON", item->bin, 1);
    initialize();
    if (run("import sys, tkinter\n"
            "assert sys.version_info >= (3, 9) and tkinter.TkVersion >= 8.6\n") != 0) {
        // 已经初始化过的解释器不再尝试重新初始化，交给后续的回退分支。
        finalize();
        return -1;
    }
    run(BOOTSTRAP);
    finalize();
    return 1;
}

// 退回直接运行解释器前先确认 Tk 可用，避免选中缺少 python-tk 的安装后白屏退出。
static int interpreter_has_tk(const char *bin) {
    pid_t child = fork();
    if (child == 0) {
        execl(bin, bin, "-B", "-c",
              "import tkinter; raise SystemExit(0 if tkinter.TkVersion >= 8.6 else 1)",
              (char *)NULL);
        _exit(127);
    }
    if (child < 0) {
        return 0;
    }
    int status = 0;
    if (waitpid(child, &status, 0) < 0) {
        return 0;
    }
    return WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

static void run_with_interpreter(const Interpreter *item, const char *entry) {
    if (item->bin[0] == '\0') {
        return;
    }
    char *const arguments[] = {(char *)item->bin, "-B", (char *)entry, NULL};
    execv(item->bin, arguments);
}

int main(int argc, char **argv) {
    char tool_dir[PATH_MAX];
    if (!resolve_tool_dir(tool_dir, sizeof tool_dir)) {
        fail("未找到工具文件。请保留完整的程序文件夹后重新打开。");
    }
    char entry[PATH_MAX];
    if (argc > 1 && argv[1][0] != '\0') {
        // 调试入口可能是相对路径，进入工具目录前先解析成绝对路径。
        if (realpath(argv[1], entry) == NULL) {
            snprintf(entry, sizeof entry, "%s", argv[1]);
        }
    } else {
        snprintf(entry, sizeof entry, "%s/sync_app.py", tool_dir);
    }
    if (access(entry, R_OK) != 0) {
        fail("未找到工具文件。请保留完整的程序文件夹后重新打开。");
    }
    if (chdir(tool_dir) != 0) {
        fail("无法进入程序目录，请检查文件夹权限。");
    }
    // Finder 不读取终端配置，补充常见 Git／Python 安装目录。
    const char *current_path = getenv("PATH");
    char path[PATH_MAX * 2];
    snprintf(path, sizeof path, "/opt/homebrew/bin:/usr/local/bin%s%s",
             (current_path && current_path[0]) ? ":" : "", current_path ? current_path : "");
    setenv("PATH", path, 1);

    Interpreter candidates[8];
    int count = 0;
    const char *home = getenv("HOME");
    char home_bin[PATH_MAX];
    if (home && home[0]) {
        snprintf(home_bin, sizeof home_bin,
                 "%s/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3.12", home);
        count = collect_prefix(home_bin, candidates, count);
        snprintf(home_bin, sizeof home_bin, "%s/.local/bin/python3.12", home);
        count = collect_prefix(home_bin, candidates, count);
    }
    count = collect_prefix("/opt/homebrew/bin/python3", candidates, count);
    count = collect_prefix("/usr/local/bin/python3", candidates, count);
    count = collect_prefix("/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
                           candidates, count);

    for (int index = 0; index < count; index++) {
        int embedded = run_embedded(&candidates[index], entry, tool_dir);
        if (embedded > 0) {
            return 0;
        }
        if (embedded < 0) {
            break;
        }
    }
    // 嵌入失败时环境改由解释器自行定位，清掉前面试探留下的路径变量。
    unsetenv("PYTHONHOME");
    unsetenv("TCL_LIBRARY");
    unsetenv("TK_LIBRARY");
    for (int index = 0; index < count; index++) {
        if (interpreter_has_tk(candidates[index].bin)) {
            run_with_interpreter(&candidates[index], entry);
        }
    }
    fail("未找到带 Tk 8.6 或更新版本的 Python。请安装包含 Tcl/Tk 的 Python 3.9 "
         "或更高版本后重试。");
    return 1;
}
