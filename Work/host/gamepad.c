#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <math.h>
#include "gamepad.h"
#include "settings.h"
#include "dos32.h"
typedef struct { WORD wButtons; BYTE bLeftTrigger, bRightTrigger; SHORT sThumbLX, sThumbLY, sThumbRX, sThumbRY; } XGP;
typedef struct { DWORD dwPacketNumber; XGP Gamepad; } XST;
typedef DWORD (WINAPI *PFN_XG)(DWORD, XST*);
static PFN_XG pXG = NULL; static int pk[512]; static int plmb = 0, prmb = 0;
void gamepad_init(void) { HMODULE m = LoadLibraryA("xinput1_4.dll"); if (!m) m = LoadLibraryA("xinput9_1_0.dll"); if (!m) m = LoadLibraryA("xinput1_3.dll"); if (m) pXG = (PFN_XG)GetProcAddress(m, "XInputGetState"); }
static void sk(int sc, int dn) { int i = (sc & 0xFF) + ((sc & 0xE000) ? 256 : 0); if (pk[i] != dn) { pk[i] = dn; dos32_key(sc, dn); } }
void gamepad_poll(double dt) { (void)dt; if (!g_cfg_ui.gp_enabled || !pXG) return; XST st; if (pXG(0, &st) != 0) return; float dz = (float)g_cfg_ui.gp_deadzone / 100.0f; float lx = st.Gamepad.sThumbLX / 32768.0f, ly = st.Gamepad.sThumbLY / 32768.0f, rx = st.Gamepad.sThumbRX / 32768.0f, ry = st.Gamepad.sThumbRY / 32768.0f; float dx_s = g_cfg_ui.gp_swap_sticks ? rx : lx; float dy_s = g_cfg_ui.gp_swap_sticks ? ry : ly; float tx_s = g_cfg_ui.gp_swap_sticks ? lx : rx; float ty_s = g_cfg_ui.gp_swap_sticks ? ly : ry; sk(0xE048, dy_s > dz); sk(0xE050, dy_s < -dz); sk(0xE04B, dx_s < -dz); sk(0xE04D, dx_s > dz); sk(0x11, ty_s > dz); sk(0x1F, ty_s < -dz); sk(0x1E, tx_s < -dz); sk(0x20, tx_s > dz); WORD b = st.Gamepad.wButtons; int active[14] = { st.Gamepad.bRightTrigger > 60, st.Gamepad.bLeftTrigger > 60, (b & 0x0200) != 0, (b & 0x0100) != 0, (b & 0x1000) != 0, (b & 0x2000) != 0, (b & 0x4000) != 0, (b & 0x8000) != 0, (b & 0x0001) != 0, (b & 0x0002) != 0, (b & 0x0004) != 0, (b & 0x0008) != 0, (b & 0x0010) != 0, (b & 0x0020) != 0 }; int lmb = 0, rmb = 0; for (int i = 0; i < 14; i++) { int act = g_cfg_ui.gp_map[i]; if (act == -1) { if (active[i]) lmb = 1; } else if (act == -2) { if (active[i]) rmb = 1; } else if (act > 0) { sk(act, active[i]); } } if (lmb != plmb || rmb != prmb) { plmb = lmb; prmb = rmb; dos32_mouse_move(0.0, 0.0, lmb + (rmb ? 2 : 0)); } }
