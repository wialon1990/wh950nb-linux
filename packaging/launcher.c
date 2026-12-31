/*
 * Запуск встроенного архива через системный CPython 3.12. Linux позволяет
 * открыть собственный ELF как ZIP. Приложение не распаковывает код в /tmp.
 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

int main(int argc, char **argv) {
    /* /proc/self/exe даёт абсолютный путь при запуске через PATH или ссылку. */
    char path[PATH_MAX + 1];
    ssize_t n = readlink("/proc/self/exe", path, PATH_MAX);
    if (n < 0 || n == PATH_MAX || argc < 1) {
        fputs("WH950NB: cannot resolve executable path\n", stderr);
        return 1;
    }
    path[n] = '\0';

    /* Изолированный режим игнорирует PYTHONPATH и пакеты из каталога запуска.
     * Системные модули GTK доступны через /usr/bin/python3.12 и dist-packages. */
    char **args = calloc((size_t)argc + 4, sizeof *args);
    if (!args) {
        return 1;
    }
    args[0] = "/usr/bin/python3.12";
    args[1] = "-I";
    args[2] = "-B";
    args[3] = path;
    for (int i = 1; i < argc; ++i) {
        args[i + 3] = argv[i];
    }
    int status = Py_BytesMain(argc + 3, args);
    free(args);
    return status;
}
