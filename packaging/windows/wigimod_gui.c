#define _WIN32_IE 0x0600
#include <windows.h>
#include <shlobj.h>
#include <commdlg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define ID_THEME 101
#define ID_FPS 102
#define ID_BRIGHT 103
#define ID_MFPS 104
#define ID_LOAD 105
#define ID_SAVE 106
#define ID_FOLDER 107
#define ID_DEFAULT 108
#define ID_STATUS 109
#define ID_PATH 111
#define ID_ACCENT 112
#define ID_TILES 113
#define ID_FLIP 114
#define ID_HOUR12 115
#define ID_HOME 116
#define ID_EDITJSON 117
#define ID_PRESET 118
#define ID_APPLYTHEME 119
#define ID_IMPORTTHEME 120
#define ID_THEMESDIR 121

#define WIDGET_GUID "7d2e2b7e-6f6e-4d1e-9f2a-3a6c1f0b9a11"
static HWND hTheme, hAccent, hTiles, hFps, hFlip, hHour12, hHome, hBright, hMfps, hStatus, hPath, hPreset;
static char cfgpath[MAX_PATH];
static char exedir[MAX_PATH];
static char enginedir[MAX_PATH];
static char user_themes_dir[MAX_PATH];

static const char *extract_after(const char *src, const char *anchor, const char *key, char *out, size_t outsz);

static const char *ACCENTS[][2] = {
    {"Lime", "#A4C400"}, {"Green", "#60A917"}, {"Emerald", "#008A00"}, {"Teal", "#00ABA9"},
    {"Cyan", "#1BA1E2"}, {"Cobalt", "#0050EF"}, {"Indigo", "#6A00FF"}, {"Violet", "#AA00FF"},
    {"Pink", "#F472D0"}, {"Magenta", "#D80073"}, {"Crimson", "#A20025"}, {"Red", "#E51400"},
    {"Orange", "#FA6800"}, {"Amber", "#F0A30A"}, {"Yellow", "#E3C800"}, {"Brown", "#825A2C"},
    {"Olive", "#6D8764"}, {"Steel", "#647687"}, {"Mauve", "#76608A"}, {"Taupe", "#87794E"}
};
static const int N_ACCENTS = sizeof(ACCENTS) / sizeof(ACCENTS[0]);

static void get_exe_dir(void) {
    char exe[MAX_PATH];
    GetModuleFileNameA(NULL, exe, MAX_PATH);
    strcpy(exedir, exe);
    char *p = strrchr(exedir, '\\');
    if (p) *p = 0;
}
static void get_cfg_path(void) {
    char appdata[MAX_PATH];
    if (SUCCEEDED(SHGetFolderPathA(NULL, CSIDL_APPDATA, NULL, 0, appdata))) {
        char dir[MAX_PATH];
        snprintf(dir, sizeof(dir), "%s\\WigiMod", appdata);
        CreateDirectoryA(dir, NULL);
        snprintf(cfgpath, sizeof(cfgpath), "%s\\dashboard.json", dir);
        snprintf(enginedir, sizeof(enginedir),
                 "%s\\G.SKILL\\WigiDashManager\\Widgets\\" WIDGET_GUID "\\engine", appdata);
        snprintf(user_themes_dir, sizeof(user_themes_dir), "%s\\themes", dir);
    } else {
        snprintf(cfgpath, sizeof(cfgpath), "%s\\dashboard.json", exedir);
        snprintf(enginedir, sizeof(enginedir), "%s\\engine", exedir);
        snprintf(user_themes_dir, sizeof(user_themes_dir), "%s\\themes", exedir);
    }
}
static int run_engine_cli(const char *tail, int wait) {
    char python[MAX_PATH], cmd[4096];
    snprintf(python, sizeof(python), "%s\\python.exe", enginedir);
    if (GetFileAttributesA(python) == INVALID_FILE_ATTRIBUTES) return -2;
    snprintf(cmd, sizeof(cmd), "\"%s\" -m wigimod %s", python, tail);
    STARTUPINFOA si; PROCESS_INFORMATION pi;
    memset(&si, 0, sizeof(si)); si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW; si.wShowWindow = SW_HIDE;
    memset(&pi, 0, sizeof(pi));
    if (!CreateProcessA(NULL, cmd, NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL,
                        enginedir[0] ? enginedir : NULL, &si, &pi)) {
        return -3;
    }
    if (!wait) {
        CloseHandle(pi.hThread); CloseHandle(pi.hProcess);
        return 0;
    }
    DWORD wr = WaitForSingleObject(pi.hProcess, 12000);
    DWORD code = 1;
    if (wr == WAIT_OBJECT_0) GetExitCodeProcess(pi.hProcess, &code);
    else TerminateProcess(pi.hProcess, 1);
    CloseHandle(pi.hThread); CloseHandle(pi.hProcess);
    return (int)code;
}
static void add_theme_dir(const char *dir) {
    char pattern[MAX_PATH];
    snprintf(pattern, sizeof(pattern), "%s\\*", dir);
    WIN32_FIND_DATAA fd;
    HANDLE h = FindFirstFileA(pattern, &fd);
    if (h == INVALID_HANDLE_VALUE) return;
    do {
        if (!(fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) continue;
        if (fd.cFileName[0] == '.') continue;
        char tj[MAX_PATH];
        snprintf(tj, sizeof(tj), "%s\\%s\\theme.json", dir, fd.cFileName);
        if (GetFileAttributesA(tj) == INVALID_FILE_ATTRIBUTES) continue;
        if (SendMessageA(hPreset, CB_FINDSTRINGEXACT, (WPARAM)-1, (LPARAM)fd.cFileName) == CB_ERR)
            SendMessageA(hPreset, CB_ADDSTRING, 0, (LPARAM)fd.cFileName);
    } while (FindNextFileA(h, &fd));
    FindClose(h);
}
static void populate_themes(const char *src) {
    SendMessageA(hPreset, CB_RESETCONTENT, 0, 0);
    char builtin[MAX_PATH];
    snprintf(builtin, sizeof(builtin), "%s\\themes", enginedir);
    add_theme_dir(builtin);
    CreateDirectoryA(user_themes_dir, NULL);
    add_theme_dir(user_themes_dir);
    char active[128] = "";
    if (src) extract_after(src, "\"theme\"", "\"preset\"", active, sizeof(active));
    int idx = 0;
    if (active[0]) {
        LRESULT r = SendMessageA(hPreset, CB_FINDSTRINGEXACT, (WPARAM)-1, (LPARAM)active);
        if (r != CB_ERR) idx = (int)r;
    }
    if (SendMessageA(hPreset, CB_GETCOUNT, 0, 0) > 0)
        SendMessageA(hPreset, CB_SETCURSEL, idx, 0);
}
static char *read_text(const char *path, long *len) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
    char *b = (char*)malloc((size_t)n + 1);
    if (!b) { fclose(f); return NULL; }
    fread(b, 1, (size_t)n, f); b[n] = 0; fclose(f);
    if (len) *len = n;
    return b;
}
static int write_text(const char *path, const char *s) {
    FILE *f = fopen(path, "wb");
    if (!f) return 0;
    fwrite(s, 1, strlen(s), f); fclose(f); return 1;
}
static void json_quote(const char *in, char *out, size_t outsz) {
    size_t j = 0;
    if (outsz < 3) { if (outsz) out[0] = 0; return; }
    out[j++] = '"';
    for (size_t i = 0; in && in[i] && j + 2 < outsz; i++) {
        unsigned char c = (unsigned char)in[i];
        if (c == '"' || c == '\\') {
            if (j + 2 >= outsz) break;
            out[j++] = '\\'; out[j++] = (char)c;
        } else if (c == '\n' || c == '\r' || c == '\t') {
            if (j + 2 >= outsz) break;
            out[j++] = '\\'; out[j++] = (char)(c == '\n' ? 'n' : (c == '\r' ? 'r' : 't'));
        } else if (c < 0x20) {
            if (j + 6 >= outsz) break;
            j += (size_t)snprintf(out + j, outsz - j, "\\u%04x", c);
        } else {
            out[j++] = (char)c;
        }
    }
    out[j++] = '"';
    out[j] = 0;
}
static int replace_after(const char *src, const char *anchor, const char *key, const char *value, char *out, size_t outsz) {
    const char *a = strstr(src, anchor);
    if (!a) { snprintf(out, outsz, "%s", src); return 0; }
    const char *k = strstr(a, key);
    if (!k) { snprintf(out, outsz, "%s", src); return 0; }
    const char *colon = strchr(k, ':');
    if (!colon) { snprintf(out, outsz, "%s", src); return 0; }
    const char *v = colon + 1;
    while (*v == ' ' || *v == '\t' || *v == '\r' || *v == '\n') v++;
    const char *vend = v;
    if (*vend == '"') {
        vend++;
        while (*vend && *vend != '"') { if (*vend == '\\' && vend[1]) vend++; vend++; }
        if (*vend == '"') vend++;
    } else {
        while (*vend && *vend != ',' && *vend != '\n' && *vend != '\r' && *vend != '}' && *vend != ' ') vend++;
    }
    size_t prefix = (size_t)(v - src);
    size_t suffix = strlen(vend);
    if (prefix + strlen(value) + suffix + 1 > outsz) return 0;
    memcpy(out, src, prefix);
    strcpy(out + prefix, value);
    strcat(out, vend);
    return 1;
}
static const char *extract_after(const char *src, const char *anchor, const char *key, char *out, size_t outsz) {
    const char *a = strstr(src, anchor);
    if (!a) return NULL;
    const char *k = strstr(a, key);
    if (!k) return NULL;
    const char *colon = strchr(k, ':');
    if (!colon) return NULL;
    const char *v = colon + 1;
    while (*v == ' ' || *v == '\t' || *v == '\r' || *v == '\n') v++;
    size_t i = 0;
    if (*v == '"') {
        v++;
        while (*v && *v != '"' && i + 1 < outsz) {
            if (*v == '\\' && v[1]) v++;
            out[i++] = *v++;
        }
    } else {
        while (*v && *v != ',' && *v != '\n' && *v != '\r' && *v != '}' && *v != ' ' && i + 1 < outsz) out[i++] = *v++;
    }
    out[i] = 0;
    return out;
}
static int is_checked(HWND h) { return SendMessageA(h, BM_GETCHECK, 0, 0) == BST_CHECKED; }
static void set_checked(HWND h, int on) { SendMessageA(h, BM_SETCHECK, on ? BST_CHECKED : BST_UNCHECKED, 0); }
static void set_status(const char *s) { SetWindowTextA(hStatus, s); }

static void load_settings(void) {
    long n = 0; char *src = read_text(cfgpath, &n);
    if (!src) { set_status("No dashboard.json yet. Click 'Install default config'."); return; }
    char val[512];
    if (extract_after(src, "\"theme\"", "\"background\"", val, sizeof(val))) {
        const char *v = val;
        if (v[0] == '#') {
            unsigned int r=0,g=0,b=0;
            if (sscanf(v+1, "%2x%2x%2x", &r, &g, &b) == 3)
                SendMessageA(hTheme, CB_SETCURSEL, (r + g + b > 600) ? 1 : 0, 0);
        } else {
            SendMessageA(hTheme, CB_SETCURSEL, _stricmp(val, "white") == 0 ? 1 : 0, 0);
        }
    } else SendMessageA(hTheme, CB_SETCURSEL, 0, 0);
    int ai = 5;
    if (extract_after(src, "\"theme\"", "\"accent\"", val, sizeof(val))) {
        for (int i = 0; i < N_ACCENTS; i++)
            if (_stricmp(val, ACCENTS[i][1]) == 0) { ai = i; break; }
    }
    SendMessageA(hAccent, CB_SETCURSEL, ai, 0);
    if (extract_after(src, "\"theme\"", "\"tiles\"", val, sizeof(val)))
        SendMessageA(hTiles, CB_SETCURSEL, _stricmp(val, "colorful") == 0 || _stricmp(val, "multicolor") == 0 ? 1 : 0, 0);
    else SendMessageA(hTiles, CB_SETCURSEL, 0, 0);
    if (extract_after(src, "\"render\"", "\"show_fps\"", val, sizeof(val)))
        set_checked(hFps, _stricmp(val, "true") == 0);
    else set_checked(hFps, 1);
    if (extract_after(src, "\"render\"", "\"live_flip\"", val, sizeof(val)))
        set_checked(hFlip, _stricmp(val, "true") == 0);
    else set_checked(hFlip, 1);
    if (extract_after(src, "\"clock\"", "\"hour12\"", val, sizeof(val)))
        set_checked(hHour12, _stricmp(val, "true") == 0);
    else set_checked(hHour12, 0);
    if (extract_after(src, "\"display\"", "\"brightness\"", val, sizeof(val)))
        SetWindowTextA(hBright, val);
    else SetWindowTextA(hBright, "80");
    if (extract_after(src, "\"kind\": \"mirror\"", "\"fps\"", val, sizeof(val)))
        SetWindowTextA(hMfps, val);
    else SetWindowTextA(hMfps, "30");
    if (extract_after(src, "\"browser\"", "\"home\"", val, sizeof(val)))
        SetWindowTextA(hHome, val);
    else SetWindowTextA(hHome, "https://duckduckgo.com/");
    populate_themes(src);
    set_status("Settings loaded.");
    free(src);
}
static int install_default(void) {
    char src[MAX_PATH];
    snprintf(src, sizeof(src), "%s\\default-dashboard.json", exedir);
    long n = 0; char *s = read_text(src, &n);
    if (!s) return 0;
    int ok = write_text(cfgpath, s); free(s); return ok;
}
static int parse_int_range(const char *s, int lo, int hi, int *out) {
    char *end = NULL;
    long v = strtol(s, &end, 10);
    while (end && (*end == ' ' || *end == '\t')) end++;
    if (!s || !*s || (end && *end) || v < lo || v > hi) return 0;
    *out = (int)v;
    return 1;
}
static void save_settings(void) {
    long n = 0; char *src = read_text(cfgpath, &n);
    if (!src) { if (install_default()) { src = read_text(cfgpath, &n); } }
    if (!src) { set_status("Could not read dashboard.json."); return; }
    char bval[64], mval[64];
    GetWindowTextA(hBright, bval, sizeof(bval));
    GetWindowTextA(hMfps, mval, sizeof(mval));
    int brightness = 0, mfps = 0;
    if (!parse_int_range(bval, 5, 100, &brightness)) {
        set_status("Brightness must be a number from 5 to 100."); free(src); return;
    }
    if (!parse_int_range(mval, 5, 30, &mfps)) {
        set_status("Extra monitor FPS must be a number from 5 to 30."); free(src); return;
    }
    size_t cap = (size_t)n * 3 + 8192;
    char *a = (char*)malloc(cap); char *b = (char*)malloc(cap);
    if (!a || !b) { free(src); free(a); free(b); set_status("Out of memory."); return; }
    char val[128], quoted[1024];
    const char *bg = SendMessageA(hTheme, CB_GETCURSEL, 0, 0) == 1 ? "\"white\"" : "\"black\"";
    if (!replace_after(src, "\"theme\"", "\"background\"", bg, a, cap)) snprintf(a, cap, "%s", src);
    if (replace_after(a, "\"theme\"", "\"preset\"", "\"\"", b, cap)) strcpy(a, b);
    int ai = (int)SendMessageA(hAccent, CB_GETCURSEL, 0, 0);
    if (ai < 0 || ai >= N_ACCENTS) ai = 5;
    json_quote(ACCENTS[ai][1], quoted, sizeof(quoted));
    if (!replace_after(a, "\"theme\"", "\"accent\"", quoted, b, cap)) strcpy(b, a); strcpy(a, b);
    const char *tiles = SendMessageA(hTiles, CB_GETCURSEL, 0, 0) == 1 ? "\"colorful\"" : "\"accent\"";
    if (!replace_after(a, "\"theme\"", "\"tiles\"", tiles, b, cap)) strcpy(b, a); strcpy(a, b);
    const char *fps = is_checked(hFps) ? "true" : "false";
    if (!replace_after(a, "\"render\"", "\"show_fps\"", fps, b, cap)) strcpy(b, a); strcpy(a, b);
    const char *flip = is_checked(hFlip) ? "true" : "false";
    if (!replace_after(a, "\"render\"", "\"live_flip\"", flip, b, cap)) strcpy(b, a); strcpy(a, b);
    const char *h12 = is_checked(hHour12) ? "true" : "false";
    if (!replace_after(a, "\"clock\"", "\"hour12\"", h12, b, cap)) strcpy(b, a); strcpy(a, b);
    char num[32];
    snprintf(num, sizeof(num), "%d", brightness);
    if (!replace_after(a, "\"display\"", "\"brightness\"", num, b, cap)) strcpy(b, a); strcpy(a, b);
    snprintf(num, sizeof(num), "%d", mfps);
    if (!replace_after(a, "\"kind\": \"mirror\"", "\"fps\"", num, b, cap)) strcpy(b, a); strcpy(a, b);
    GetWindowTextA(hHome, val, sizeof(val));
    json_quote(val, quoted, sizeof(quoted));
    if (!replace_after(a, "\"browser\"", "\"home\"", quoted, b, cap)) strcpy(b, a); strcpy(a, b);
    int ok = write_text(cfgpath, a);
    free(src); free(a); free(b);
    set_status(ok ? "Saved! The running widget/control panel reloads theme/clock changes live."
                  : "Save failed.");
}
static void open_folder(void) {
    char dir[MAX_PATH]; strcpy(dir, cfgpath);
    char *p = strrchr(dir, '\\'); if (p) *p = 0;
    ShellExecuteA(NULL, "open", dir, NULL, NULL, SW_SHOWNORMAL);
}
static void edit_json(void) {
    if (GetFileAttributesA(cfgpath) == INVALID_FILE_ATTRIBUTES) install_default();
    ShellExecuteA(NULL, "open", cfgpath, NULL, NULL, SW_SHOWNORMAL);
}
static void open_themes_dir(void) {
    CreateDirectoryA(user_themes_dir, NULL);
    ShellExecuteA(NULL, "open", user_themes_dir, NULL, NULL, SW_SHOWNORMAL);
}
static void apply_selected_theme(void) {
    int idx = (int)SendMessageA(hPreset, CB_GETCURSEL, 0, 0);
    if (idx == CB_ERR) { set_status("No theme selected."); return; }
    char id[128];
    SendMessageA(hPreset, CB_GETLBTEXT, idx, (LPARAM)id);
    char args[1024];
    snprintf(args, sizeof(args), "themes apply \"%s\" --config \"%s\"", id, cfgpath);
    int rc = run_engine_cli(args, 1);
    if (rc == 0) {
        load_settings();
        char msg[256];
        snprintf(msg, sizeof(msg), "Applied theme '%s' (reloads live in the widget).", id);
        set_status(msg);
    } else {
        char msg[256];
        snprintf(msg, sizeof(msg), "Could not apply theme (engine exit %d). Is the widget installed?", rc);
        set_status(msg);
    }
}
static void import_theme_zip(void) {
    char file[MAX_PATH] = "";
    OPENFILENAMEA ofn;
    memset(&ofn, 0, sizeof(ofn));
    ofn.lStructSize = sizeof(ofn);
    ofn.lpstrFilter = "Theme archives (*.zip)\0*.zip\0All files (*.*)\0*.*\0";
    ofn.lpstrFile = file;
    ofn.nMaxFile = sizeof(file);
    ofn.lpstrTitle = "Import WigiMod theme .zip";
    ofn.Flags = OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR;
    if (!GetOpenFileNameA(&ofn)) return;
    char args[2048];
    snprintf(args, sizeof(args), "themes import \"%s\"", file);
    int rc = run_engine_cli(args, 1);
    if (rc == 0) {
        load_settings();
        set_status("Theme imported into the user themes folder; select it and press Apply.");
    } else {
        set_status("Theme import failed (check the .zip and engine install).");
    }
}
static HWND mk(const char *cls, const char *text, DWORD style, int x, int y, int w, int h, HWND parent, int id) {
    return CreateWindowExA(0, cls, text, WS_CHILD | WS_VISIBLE | style, x, y, w, h, parent, (HMENU)(INT_PTR)id, NULL, NULL);
}
static LRESULT CALLBACK WndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_CREATE: {
        mk("STATIC", "WigiMod Control Panel", WS_VISIBLE, 20, 14, 520, 26, hwnd, 0);
        mk("STATIC", "Configure the shared dashboard.json used by the WigiDash Manager widget.", 0, 20, 40, 620, 20, hwnd, 0);
        mk("STATIC", "Background", 0, 20, 78, 110, 20, hwnd, 0);
        hTheme = mk("COMBOBOX", "", CBS_DROPDOWNLIST | WS_VSCROLL, 140, 74, 140, 100, hwnd, ID_THEME);
        SendMessageA(hTheme, CB_ADDSTRING, 0, (LPARAM)"black");
        SendMessageA(hTheme, CB_ADDSTRING, 0, (LPARAM)"white");
        SendMessageA(hTheme, CB_SETCURSEL, 0, 0);
        mk("STATIC", "Accent", 0, 300, 78, 80, 20, hwnd, 0);
        hAccent = mk("COMBOBOX", "", CBS_DROPDOWNLIST | WS_VSCROLL, 390, 74, 170, 180, hwnd, ID_ACCENT);
        for (int i = 0; i < N_ACCENTS; i++) {
            char label[64];
            snprintf(label, sizeof(label), "%s  %s", ACCENTS[i][0], ACCENTS[i][1]);
            SendMessageA(hAccent, CB_ADDSTRING, 0, (LPARAM)label);
        }
        SendMessageA(hAccent, CB_SETCURSEL, 5, 0);
        mk("STATIC", "Tiles", 0, 20, 114, 110, 20, hwnd, 0);
        hTiles = mk("COMBOBOX", "", CBS_DROPDOWNLIST | WS_VSCROLL, 140, 110, 160, 100, hwnd, ID_TILES);
        SendMessageA(hTiles, CB_ADDSTRING, 0, (LPARAM)"one accent");
        SendMessageA(hTiles, CB_ADDSTRING, 0, (LPARAM)"colorful");
        SendMessageA(hTiles, CB_SETCURSEL, 0, 0);
        hFps = mk("BUTTON", "Show FPS chip", BS_AUTOCHECKBOX | WS_CHILD | WS_VISIBLE, 330, 110, 150, 22, hwnd, ID_FPS);
        set_checked(hFps, 1);
        hFlip = mk("BUTTON", "Live tile flips", BS_AUTOCHECKBOX | WS_CHILD | WS_VISIBLE, 500, 110, 150, 22, hwnd, ID_FLIP);
        set_checked(hFlip, 1);
        mk("STATIC", "Browser home", 0, 20, 150, 110, 20, hwnd, 0);
        hHome = mk("EDIT", "https://duckduckgo.com/", WS_BORDER, 140, 146, 470, 24, hwnd, ID_HOME);
        mk("STATIC", "Brightness", 0, 20, 188, 110, 20, hwnd, 0);
        hBright = mk("EDIT", "80", WS_BORDER | ES_NUMBER, 140, 184, 80, 24, hwnd, ID_BRIGHT);
        mk("STATIC", "Extra monitor FPS", 0, 250, 188, 140, 20, hwnd, 0);
        hMfps = mk("EDIT", "30", WS_BORDER | ES_NUMBER, 400, 184, 80, 24, hwnd, ID_MFPS);
        hHour12 = mk("BUTTON", "12-hour clock", BS_AUTOCHECKBOX | WS_CHILD | WS_VISIBLE, 500, 184, 150, 22, hwnd, ID_HOUR12);
        mk("STATIC", "Theme", 0, 20, 226, 60, 20, hwnd, 0);
        hPreset = mk("COMBOBOX", "", CBS_DROPDOWNLIST | WS_VSCROLL, 84, 222, 160, 180, hwnd, ID_PRESET);
        mk("BUTTON", "Apply theme", 0, 252, 222, 92, 26, hwnd, ID_APPLYTHEME);
        mk("BUTTON", "Import zip", 0, 352, 222, 92, 26, hwnd, ID_IMPORTTHEME);
        mk("BUTTON", "Themes folder", 0, 452, 222, 112, 26, hwnd, ID_THEMESDIR);
        mk("BUTTON", "Load", 0, 20, 260, 94, 28, hwnd, ID_LOAD);
        mk("BUTTON", "Save settings", 0, 122, 260, 112, 28, hwnd, ID_SAVE);
        mk("BUTTON", "Open config folder", 0, 242, 260, 142, 28, hwnd, ID_FOLDER);
        mk("BUTTON", "Edit JSON", 0, 392, 260, 92, 28, hwnd, ID_EDITJSON);
        mk("BUTTON", "Install default config", 0, 492, 260, 150, 28, hwnd, ID_DEFAULT);
        hPath = mk("STATIC", "", 0, 20, 302, 680, 20, hwnd, ID_PATH);
        hStatus = mk("STATIC", "", 0, 20, 326, 680, 36, hwnd, ID_STATUS);
        mk("STATIC", "The WigiMod widget runs inside WigiDash Manager as a 5x4 widget and reloads this config\n"
                     "live. Theme changes can be applied above; weather locations, feeds and per-tile overrides\n"
                     "are editable via Edit JSON. Community themes: drop a folder in Themes folder or import a .zip.", 0, 20, 370, 700, 64, hwnd, 0);
        SetWindowTextA(hPath, cfgpath);
        load_settings();
        return 0;
    }
    case WM_COMMAND: {
        int id = LOWORD(wp);
        if (id == ID_LOAD) load_settings();
        else if (id == ID_SAVE) save_settings();
        else if (id == ID_FOLDER) open_folder();
        else if (id == ID_EDITJSON) edit_json();
        else if (id == ID_DEFAULT) { set_status(install_default() ? "Default config installed." : "Could not install default config."); load_settings(); }
        else if (id == ID_APPLYTHEME) apply_selected_theme();
        else if (id == ID_IMPORTTHEME) import_theme_zip();
        else if (id == ID_THEMESDIR) open_themes_dir();
        return 0;
    }
    case WM_DESTROY: PostQuitMessage(0); return 0;
    }
    return DefWindowProcA(hwnd, msg, wp, lp);
}
int WINAPI WinMain(HINSTANCE inst, HINSTANCE prev, LPSTR cmd, int show) {
    (void)prev; (void)cmd;
    get_exe_dir(); get_cfg_path();
    WNDCLASSA wc; memset(&wc, 0, sizeof(wc));
    wc.lpfnWndProc = WndProc; wc.hInstance = inst; wc.hCursor = LoadCursor(NULL, IDC_ARROW);
    wc.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1); wc.lpszClassName = "WigiModPanel";
    RegisterClassA(&wc);
    HWND hwnd = CreateWindowExA(0, "WigiModPanel", "WigiMod Control Panel", WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX,
                                100, 40, 760, 480, NULL, NULL, inst, NULL);
    ShowWindow(hwnd, show); UpdateWindow(hwnd);
    MSG msg; while (GetMessage(&msg, NULL, 0, 0)) { TranslateMessage(&msg); DispatchMessage(&msg); }
    return 0;
}
