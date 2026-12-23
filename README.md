<p align="center">
  <img src="logo.jpg" alt="Armored Fist 2" width="600">
</p>

# Armored Fist 2 (v1.03) - Static Recompilation

Native Windows static recompilation of NovaLogic's **Armored Fist 2** (1998, v1.03 DOS) with OpenGL / GDI rendering, OPL3 FM & Sound Blaster audio (`ymfm`), mouse and XInput gamepad support.

**No original game data is included in this repository.** You must provide your own copy of Armored Fist 2 v1.03.

## How to Build & Run

1. Copy your original **Armored Fist 2 v1.03** `AF2.EXE` into `Work/`.
2. Copy your original game data files (`*.PFF`, etc.) into `Game/`.
3. Ensure Python 3 (with `capstone`) and MinGW-w64 (`g++` / `gcc`) are installed (check `MINGW` path in `Work/compile.cmd`).
4. Run `build.cmd` from the repository root (`SETUP.CFG` and `AF2PREFS.CFG` are created automatically on first launch).
5. Launch `Game/af2_recomp.exe`.

## Controls & Hotkeys

- `Alt + Enter` - Toggle Fullscreen
- `Ctrl + F12` - Open Settings dialog (OpenGL/GDI, 16:9 / 4:3 aspect ratio, Hybrid / Smooth / Pixel / Edge-GLSL filters, mouse & controller options)

---
*Made by Google AI, tested by Human hands.*
