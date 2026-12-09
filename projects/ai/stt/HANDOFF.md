# Speech-to-text setup handoff

## Follow-up diagnostics (2026-11-27)
- Move completed: app and extracted model are now under this workspace's `nerd-dictation/`; model archive was moved here too.
- Python 3.8/Vosk import and model load passed. `parec`, `xdotool`, PulseAudio and X11 (`DISPLAY=:1`) are available.
- Default OpenComm by Shokz Bluetooth microphone reports unmuted at 100%, but two captures returned only zero samples (RMS/peak 0). Hardware mute or a Bluetooth issue remains possible; cause not established.
- Built-in Digital Microphone capture has signal (RMS about 976, peak 6989). Use its explicit PulseAudio source without changing the system default.
- Isolated `xdotool` test successfully typed `dictation test` into a focused temporary Tk entry. This does not yet verify Copilot chat insertion.
- Added VS Code tasks: `Dictation: Start (built-in microphone)` and `Dictation: Stop`. Use Command Palette → Tasks: Run Task. Start uses the relocated model, 16 kHz capture, continuous typing, and no user config hooks.
- Focus the intended chat input before speaking. Dictation types into whichever field is focused; stop before switching thisptasto a terminal or other application. No automatic Enter/send action is configured.
- Real speech recognition and insertion into Copilot chat still require a live user check. No audio recordings were saved by diagnostics.

## Original handoff (historical; superseded above)

## Goal
- Free, offline speech dictation directly into the focused VS Code Copilot chat input on Ubuntu 20.04, X11.
- User requested moving the installation and downloaded model into `/home/anafi/dev/design-engine/projects/ai/stt` and will open that folder in a new chat.
- Continue by doing the move and diagnostics, rather than repeating manual testing instructions.

## Current installation
- App: `/home/anafi/.local/share/nerd-dictation`
- Source: https://github.com/ideasman42/nerd-dictation
- Downloaded/extracted English model: `/home/anafi/.local/share/nerd-dictation/vosk-model-small-en-us-0.15`
- Download archive: `/home/anafi/vosk-model-small-en-us-0.15.zip` (check existence).
- The alternative model path ending in `/model` was missing; use the actual extracted directory above.
- Python 3.8; user pip available. Confirm `vosk` imports successfully.
- `parec` exists. `xdotool` and `libxdo3` were successfully installed with apt.
- Desktop session was confirmed as `x11`.

## Status and unresolved issue
- Model download and extraction succeeded (about 39 MB).
- Dictation command ran without a visible error after extraction, but microphone capture and insertion into chat were NEVER verified.
- Most recent dictation attempt ended with exit code 130 (interrupted). Check processes before starting another instance.
- User reported no success and wants the assistant to launch and check everything.
- Last command used:

```bash
cd ~ && ~/.local/share/nerd-dictation/nerd-dictation begin --vosk-model-dir="$HOME/.local/share/nerd-dictation/vosk-model-small-en-us-0.15"
```

## Why previous diagnostics failed
- Git pull relocated the original project from `/home/anafi/dev/design-engine/projects/3d/gazebo/URDF-Humanoid-Arm` to `projects/robotics/machi-1`.
- Assistant terminal creation failed before executing commands because the old VS Code workspace directory no longer existed. Prefixing commands with `cd ~` did not fix terminal creation.
- Opening this `stt` folder as the new workspace should remove that blocker.

## Move request: NOT completed
- The destination existed and was empty when inspected.
- Attempted to create/run a task to move the app and model archive, but it returned `Task not found: Move nerd-dictation into stt`.
- Do not assume any move happened. Inspect source and destination, including any `.vscode/tasks.json` left by that attempt.
- Intended app destination: `/home/anafi/dev/design-engine/projects/ai/stt/nerd-dictation` (the extracted model moves with it).
- Move the downloaded archive here too if present. Avoid overwriting existing files.
- Shared system packages and Python dependencies are not project files; leave them installed unless a project-local virtual environment is deliberately configured.

## Next steps
1. Inspect paths and safely complete the requested move.
2. Verify Python/Vosk import, model files, `parec`, `xdotool`, X11/display variables, and running dictation processes.
3. Inspect PulseAudio sources, default microphone, mute state, and volume. Avoid changing unrelated audio settings.
4. Check nerd-dictation's own help/source for supported diagnostic options. Separate audio recognition failures from text-injection failures.
5. Start dictation using the relocated model path and keep it running while the user focuses the chat input and speaks. Do not auto-send chat messages.
6. Provide a simple reusable launch/stop workflow once verified. Do not claim speech input works solely because the process stays running.