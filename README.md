<p align="center">
  <img src="logo.jpg" alt="Armored Fist 2" width="600">
</p>

# Armored Fist 2 (v1.03) - Static Recompilation

Native Windows static recompilation of NovaLogic's **Armored Fist 2** (1998, v1.03 DOS) with OpenGL / GDI rendering, OPL3 FM & Sound Blaster audio (`ymfm`), mouse and XInput gamepad support.

**No original game data is included in this repository.** You must provide your own copy of Armored Fist 2 and the official v1.03 patch.

## How to Prepare Game Files & Build

1. Perform a **minimal installation** of **Armored Fist 2** using **DOSBox**.
2. Install the official **v1.03 patch** over that installation.
3. Copy the entire contents of the installed game folder into `Game/`.
4. Copy the following archive files from the `NOVA` folder on your game CD/image into `Game/`:
   - `mission.res`
   - `music.res`
   - `resource.res`
   - `terrain.res`
   - `video.res`
   - `voice.res`
   - `voiceb.res`
5. Copy the patched `AF2.EXE` (v1.03) from `Game/` into `Work/`.
6. Ensure Python 3 (with `capstone`) and MinGW-w64 (`g++` / `gcc`) are installed (verify the `MINGW` path in `Work/compile.cmd`).
7. Run `build.cmd` from the repository root (`SETUP.CFG` and `AF2PREFS.CFG` are generated automatically on first launch).
8. Launch `Game/af2_recomp.exe`.

## Testing Status

- **Completed:** `Solo Duty / Village Recon`
- **Tested:** Training missions
- Full campaign and remaining missions are not yet fully tested.

## Controls & Hotkeys

- `Alt + Enter` - Toggle Fullscreen
- `Ctrl + F12` - Open Settings dialog (OpenGL/GDI, 16:9 / 4:3 aspect ratio, Hybrid / Smooth / Pixel / Edge-GLSL filters, mouse & controller options)

---
*Made by Google AI, tested by Human hands.*
