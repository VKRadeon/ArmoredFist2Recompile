#pragma once
#include <windows.h>
typedef struct {
    int use_opengl;
    int aspect_16_9;
    int filter_mode;
    int fullscreen;
    int mouse_rel;
    int gp_enabled;
    int gp_deadzone;
    int gp_sens;
    int gp_swap_sticks;
    int gp_map[14];
} af2_settings_t;
extern af2_settings_t g_cfg_ui;
void settings_init(const char* exedir);
void settings_save(void);
void settings_open_dialog(HWND parent, void (*on_apply)(void));
int settings_is_open(void);
