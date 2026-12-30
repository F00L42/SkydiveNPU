// A relocatable CPython host. Resolve everything from this executable, never
// from the current working directory, the user registry, or a system Python.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <wchar.h>

typedef int (__cdecl *python_main)(int, wchar_t **);

#ifdef SKYDIVE_PILOT
int wmain(void) {
#else
int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR cmd, int show) {
#endif
    int argc;
    wchar_t **src = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!src) goto fail;
#ifdef SKYDIVE_DEMO
    // This launcher cannot be redirected into the live client, even when
    // renamed or used in an installation with a service and auto-start.
    if (argc != 1) {
        LocalFree(src);
        return 1;
    }
#endif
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
#ifdef SKYDIVE_DEMO
    wchar_t **argv = (wchar_t **)LocalAlloc(LPTR, 7 * sizeof(wchar_t *));
#else
    wchar_t **argv = (wchar_t **)LocalAlloc(LPTR, (argc + 5) * sizeof(wchar_t *));
#endif
    if (!argv) goto fail;
    argv[0] = src[0];
    argv[1] = L"-I";
    argv[2] = L"-B";
    argv[3] = L"-m";
#ifdef SKYDIVE_PILOT
    argv[4] = L"bench.duplex.entry";
#elif defined(SKYDIVE_DISPLAY)
    argv[4] = L"bench.display_probe";
#else
    argv[4] = L"deploy.portable_entry";
#endif
#ifdef SKYDIVE_DEMO
    argv[5] = L"--offline-demo";
    int status = run(6, argv);
#else
    for (int i = 1; i < argc; ++i) argv[i + 4] = src[i];
    int status = run(argc + 4, argv);
#endif
    LocalFree(argv);
    LocalFree(src);
    return status;
fail:
#ifdef SKYDIVE_PILOT
    if (src) LocalFree(src);
#else
    if (src) {
        int silent = 0;
        for (int i = 1; i < argc; ++i)
            if (!wcscmp(src[i], L"--check") || !wcscmp(src[i], L"--self-test")
                || !wcscmp(src[i], L"--diagnose")) silent = 1;
        LocalFree(src);
        if (silent) return 1;
    }
#ifdef SKYDIVE_DISPLAY
    MessageBoxW(NULL, L"Please extract the complete Display ZIP.", L"Skydive", MB_OK | MB_ICONERROR);
#else
    MessageBoxW(NULL, L"Please extract the complete ZIP before starting the client.",
                L"Skydive", MB_OK | MB_ICONERROR);
#endif
#endif
    return 1;
}
