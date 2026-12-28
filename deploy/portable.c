// A windowed CPython host. Resolve everything from this executable, never
// from the current working directory, the user registry, or a system Python.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

typedef int (__cdecl *python_main)(int, wchar_t **);

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR cmd, int show) {
    int argc;
    wchar_t **src = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!src) goto fail;
    wchar_t path[32768];
    DWORD n = GetModuleFileNameW(NULL, path, ARRAYSIZE(path));
    if (!n || n >= ARRAYSIZE(path) - 40) goto fail;
    wchar_t *name = wcsrchr(path, L'\\');
    if (!name) goto fail;
    wcscpy(name, L"\\runtime");
    if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_USER_DIRS)
        || !AddDllDirectory(path)) goto fail;
    wcscpy(name, L"\\runtime\\python312._pth");
    if (GetFileAttributesW(path) == INVALID_FILE_ATTRIBUTES) goto fail;
    wcscpy(name, L"\\runtime\\python312.dll");
    HMODULE python = LoadLibraryExW(path, NULL, LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_USER_DIRS);
    if (!python) goto fail;
    python_main run = (python_main)GetProcAddress(python, "Py_Main");
    if (!run) goto fail;
    wchar_t **argv = (wchar_t **)LocalAlloc(LPTR, (argc + 5) * sizeof(wchar_t *));
    if (!argv) goto fail;
    argv[0] = src[0];
    argv[1] = L"-I";
    argv[2] = L"-B";
    argv[3] = L"-m";
    argv[4] = L"deploy.portable_entry";
    for (int i = 1; i < argc; ++i) argv[i + 4] = src[i];
    int status = run(argc + 4, argv);
    LocalFree(argv);
    LocalFree(src);
    return status;
fail:
    if (src) {
        int silent = 0;
        for (int i = 1; i < argc; ++i)
            if (!wcscmp(src[i], L"--check") || !wcscmp(src[i], L"--self-test")) silent = 1;
        LocalFree(src);
        if (silent) return 1;
    }
    MessageBoxW(NULL, L"Please extract the complete ZIP before starting the client.",
                L"Skydive", MB_OK | MB_ICONERROR);
    return 1;
}
