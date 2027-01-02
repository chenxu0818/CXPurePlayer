# CXPurePlayer v1.2.4

English · [简体中文](README.zh-CN.md)

A local video player and IPTV player built on PySide6 and libmpv, with a modern, tech-style interface. Windows ships as a single-file EXE; macOS 11+ builds are available for Apple Silicon and Intel. Ready to run out of the box.

> **macOS note:** Starting with v1.0.4, macOS is no longer maintained. The v1.0.3 macOS DMGs (Apple Silicon and Intel) remain published and usable; ongoing fixes and new features are Windows-only. Windows configuration and data are still written next to the EXE, so existing v1.0.2/v1.0.3 usage is unchanged.

## Features

### Implemented (v1.0.0 baseline + v1.0.1 / v1.0.2 / v1.0.3 / v1.0.4 / v1.0.5 / v1.0.6 / v1.0.7 / v1.0.8 / v1.0.9 / v1.0.10 / v1.1.0 / v1.1.3 / v1.1.4 / v1.1.5 / v1.1.6 / v1.1.7 / v1.1.8 / v1.1.9 / v1.2.0 / v1.2.1 / v1.2.2 / v1.2.3 / v1.2.4)

- Local playback: play / pause / stop / seeking / fullscreen / mute and volume, with 8 speed steps. The current speed is shown as a badge in the top-right of the title bar (for example `0.75x`, `1.0x`, `1.25x`); click it to switch instantly.
- Open files: `Ctrl+O`, drag and drop onto the video area, command-line arguments, and Windows file association (right-click Open With or double-click an associated file).
- Resume position: optionally saves progress per file in `settings.ini`, resumes automatically, clears on completion, and discards records older than 30 days.
- Tracks and subtitles: built-in audio / subtitle switching with selection markers, plus external audio tracks and subtitle files (with encoding selection).
- Properties: sectioned MediaInfo report (General / Video / Audio / Subtitles / Menu) with duplicate fields collapsed, long values wrapped, and one-click copy. `Tab` opens a combined playback / video / audio info OSD that can be scrolled.
- Screenshots: single frame, source-resolution N×M thumbnail grid, and continuous capture (default 60-second interval, 5 frames). All output PNG at source resolution, with the video name prefix and a timestamp.
- IPTV: local m3u / m3u8 import and export, channel add / edit / remove, channel tree management, and temporary playback of a channel URL. The IPTV page keeps only channel management; import and export are icon buttons with tooltips.
- Recording: `IPTV → New Recording Task` / `IPTV → Show Recording Tasks` creates and lists tasks in a separate window. Channels are chosen from imported channels. Supports concurrent timed recording of multiple channels, source / TS / MP4 / MKV container selection (remux only, no re-encode), stop / cancel, stream retry, and task recovery after restart.
- Theme and language: 7 themes and Simplified Chinese / Traditional Chinese / English. Switching updates the main window, dialogs, and drawers immediately; list widths stay stable across languages.
- Resolution adaptive: covers 720p to 6K and system DPI 100%–200%, with an automatic tier and manual override (80%–200%). Scaling affects only the UI, not video, screenshots, or recording output.
- Frameless window: the title bar, video area, and empty control-bar areas can be dragged to move; all four edges and corners can be dragged to resize. After opening a video the aspect ratio is locked and the video area fills without black bars. The bottom control bar is 70% of the original height.
- Fullscreen: the title bar and control bar hide automatically and slide in from the top / bottom edges on mouse hover, then slide out. `Enter`, `Esc`, or the top-right button restores the previous window state. `Space` still toggles playback and `←` / `→` still seek while fullscreen. The playlist floats on the right above the control bar and can be collapsed again.
- Logs: general logs `log/yyyy-MM-dd.log` and recording logs `log/yyyy-MM-dd-record.log` are separate and auto-clean files older than 30 days.
- Recording task selection (v1.0.1): click a row to select, click again to deselect; buttons are enabled by the current selection; editing is limited to one task, and Open Folder is available on all tasks.
- File dialogs (v1.0.1): the left navigation of open / save / folder dialogs adds a Desktop shortcut.
- Start on boot (v1.0.1): a Settings-page option backed by the current-user registry Run key.
- Open-with-directory list (v1.0.1): opening a local video loads all videos in the same folder into the playlist.
- Mouse fullscreen (v1.0.1, changed in v1.0.4): double-click on the video area now toggles play / pause; fullscreen remains available via `F11` and the menu.
- Scheduled recording (v1.0.2): frequency Once / Daily / Weekly / Custom. Once uses a concrete date and time; Daily repeats at a start / end time each day; Weekly picks multiple weekdays; Custom picks up to 5 dates. Recurring tasks roll forward automatically and output names include an execution index.
- Two-level channel selection (v1.0.2): the recording task channel picker is now Group → Channel.
- All-audio-track recording (v1.0.2): prefers a system ffmpeg with `-map 0 -c copy` to preserve every audio / video stream, and falls back to libmpv `stream-record` when ffmpeg is unavailable. ffmpeg is optional and not bundled.
- Control-bar guards (v1.0.2): playback buttons are disabled when no media is open, and menus / shortcuts ignore empty actions.
- Disk space (v1.0.2): the free-space hint in the recording dialog is shown in GB.
- Cross-platform (v1.0.3): macOS 11+ support for Apple Silicon (arm64) and Intel (x86_64), PingFang font on macOS, Microsoft YaHei on Windows. Windows data stays next to the EXE.
- macOS data and compliance (v1.0.3): the macOS build writes config, recordings, and logs to `~/Library/Application Support/CXPurePlayer` and bundles the LGPL libmpv runtime and licenses. Windows-only Start on Boot is hidden on macOS.
- Task list refresh (v1.0.4): all fields render on a single line with an ellipsis when too wide; Output is split into Output Folder and Output File (file name only); Open Folder works for every task; Open File joins the output folder and file name.
- Continuous capture interval (v1.0.4): the default interval changed from 1 second to 60 seconds.
- Slider handles (v1.0.4): the seek bar and volume bar use small round handles instead of large squares.
- Seek guard (v1.0.5): clicking the progress bar with no media open no longer sends an invalid seek command to mpv.
- Taskbar minimize (v1.0.5): clicking the taskbar icon minimizes the frameless window.
- Secondary subtitles (v1.0.5): `Tracks → Subtitles → Secondary Subtitles` can select an embedded or external subtitle as a second track, rendered above the video.
- Subtitle defaults (v1.0.5): each newly loaded file selects the first subtitle track as the main subtitle and leaves the secondary subtitle disabled. External subtitles support SRT / ASS / SSA / VTT and PGS `.sup` (Blu-ray bitmap subtitles); added files are selected immediately.
- Subtitle drag and drop (v1.0.5): dropping a subtitle onto the video area adds it only when a video is already open; with no video open the drop is ignored instead of opening a new window.

### Planned (P1)

- A/V sync, subtitle styling.
- Recent files and playlist persistence, always-on-top, custom aspect ratio.
- Instant recording, recording confirmation, channel sorting and enable / disable toggles.
- External track removal and subtitle encoding UI.
- Screenshot format output and JPG quality (currently all screenshots are PNG; the format option is a placeholder).
- OSD auto-hide, mixed-DPI multi-monitor follow, About dialog version details.

### Planned (long term)

- Picture-in-picture, sleep timer, auto-next episode.
- Generic URL streams, EPG / catch-up, online m3u8 list fetching.

## Download and install

Current version: **v1.2.4**. A Windows x64 single-file EXE is provided. The v1.0.3 macOS DMGs remain published but are no longer maintained.

| Platform                | File                                   | Notes                                                                  |
| ----------------------- | -------------------------------------- | ---------------------------------------------------------------------- |
| Windows 10 / 11 x64     | `CXPurePlayer-v1.2.4-win-x64.exe`      | Single-file EXE, no install needed, bundles LGPL libmpv and Qt runtime |
| macOS 11+ Apple Silicon | `CXPurePlayer-v1.0.3-macos-arm64.dmg`  | v1.0.3 only, no further maintenance                                    |
| macOS 11+ Intel         | `CXPurePlayer-v1.0.3-macos-x86_64.dmg` | v1.0.3 only, no further maintenance                                    |

- On Windows, just double-click the EXE. Configuration and data are written next to it: `settings.ini`, `channels.json`, `recordings.json`, `record/`, matching v1.0.2 usage.
- On macOS, open the DMG and drag the app to Applications. Config, recordings, and logs go to `~/Library/Application Support/CXPurePlayer`. The app is ad-hoc signed but not notarized; if macOS blocks the first launch, right-click the app and choose Open.
- No separate FFmpeg / ffprobe install is required for playback and recording. For all-audio-track recording and richer property probing, install ffmpeg / ffprobe yourself (macOS looks in `/opt/homebrew/bin` and `/usr/local/bin`).
- For Windows file association, right-click a video in Explorer, choose Open With, and select this EXE.

## Quick start

1. Run the Windows EXE or the matching macOS DMG.
2. Press `Ctrl+O`, drop in a video file, or open one through file association.
3. Use Space to play / pause, arrow keys to seek and adjust volume, and the speed badge in the top-right to change speed.
4. Press `Tab` for the playback info OSD and `F6` / `Ctrl+L` for the playlist.
5. Open the right-side IPTV panel to import a local m3u / m3u8 file, or press `Ctrl+U` to play a channel URL temporarily.
6. Use `IPTV → New Recording Task` to schedule a recording, and `IPTV → Show Recording Tasks` to stop or cancel it.

## Preview

![CXPurePlayer main window](docs/ui-preview-en.png)

## Details

### Playback, speed, and resume

- Supports common local audio / video formats and external tracks / subtitles; playback stops at the end by default.
- Speed is shown as selected: `1.0x` / `2.0x` for integers and `0.75x` / `1.25x` for fractions, with no rounding.
- With Resume Position enabled, each video is tracked independently. Only local files participate; live channels are not recorded.

### Properties and Tab OSD

- Properties is a single read-only, word-wrapped MediaInfo-style report covering container, video streams, audio streams, subtitle tracks, and chapters. Scan type (progressive / interlaced top or bottom field first) is shown for both local files and live IPTV. Cover art is shown as an attachment, not mistaken for a video stream.
- The Tab OSD is an opaque rounded overlay in the top-left of the video area with no border. It uses a 16-row layout at 20-row height and scrolls when the available height is exceeded.

### Three screenshot modes

- Single frame: outputs the current frame as a source-resolution PNG.
- Thumbnail: assembles a custom N×M grid into one PNG, default 2×5.
- Continuous: captures frames at a configurable count and interval, default 5 frames at 60 seconds; runs in a background thread and can be cancelled.
- All three save to the EXE directory by default, allow choosing a location each time, and do not remember the location across operations.

### IPTV and recording

- Local m3u / m3u8 files can be imported, merged with de-duplication, and exported. Relative URLs are resolved against the playlist directory.
- Channel management supports add / edit / remove. Recording tasks support create, edit, stop (recording only), cancel, delete, and open output file / folder. The task list shows creation time (to the second) and frequency (Once / Daily / Weekly / Custom), with single-row selection and per-task actions.
- Recording uses libmpv `stream-record` by default with source container, or TS / MP4 / MKV. FLV is not offered and no re-encoding is performed.
- On exit, recording tasks are stopped cleanly and files are saved. Stream interruptions are retried at the configured interval, and task submission is blocked when disk space is low.


### Theme, language, and scaling

- Theme, language, and UI scaling share one global sync mechanism: switching refreshes the main window, menus, drawers, dialogs, and Tab OSD immediately without a restart.
- Automatic scaling uses tiers based on the primary screen's logical resolution; manual scaling ranges from 80% to 200%. Fit Current Screen writes the current automatic tier.
- All UI dimensions come from one `Metrics` instance and QSS is rebuilt with the theme and scale. Video rendering and output resolution are unaffected by UI scaling.

### Window and logs

- Frameless main window: the title bar is draggable, the video area and empty control-bar areas can be dragged to move, and the four edges / corners show resize cursors and can be dragged to resize. The bottom bar is about 70% of its original height (34px at 100% scale), with matching icon-button spacing.
- After opening a video, resizing is locked to the video's display aspect ratio and the video fills the area without black bars. Without a video, the window can be resized freely.
- In fullscreen, the title bar, menu bar, progress bar, and control bar become overlays and the video fills the screen. Hovering the top edge slides in the title bar; hovering the bottom edge slides in the progress and control bars. Overlays animate position only and do not change the video area size.
- From a maximized window, `Enter`, `Esc`, or the fullscreen top-right button exits fullscreen and restores the maximized state; from a normal window it restores the previous geometry. `Space`, `←`, and `→` are handled by dedicated shortcuts.
- In fullscreen the playlist becomes a right-side floating panel ending above the progress bar, so it never covers the bottom list button; click again to collapse. Exiting fullscreen restores the docked playlist.
- General and recording logs are separate, recording UI / playback issues and recording task events respectively.

## Shortcuts

| Shortcut  | Action                                  | Shortcut        | Action                               |
| --------- | --------------------------------------- | --------------- | ------------------------------------ |
| `Ctrl+O`  | Open file                               | `Ctrl+Q`        | Quit                                 |
| `Ctrl+U`  | Open IPTV channel URL                   | `Ctrl+L` / `F6` | Playlist                             |
| `Ctrl+I`  | Properties                              | `Ctrl+,`        | Settings                             |
| `Tab`     | Playback info OSD                       | `Space`         | Play / Pause (fullscreen too)        |
| `S`       | Stop                                    | `Enter` / `F11` | Fullscreen / exit and restore        |
| `Esc`     | Exit fullscreen and restore / close OSD | `←` / `→`       | Seek back / forward (fullscreen too) |
| `↑` / `↓` | Volume up / down                        | `M`             | Toggle mute                          |
| `Alt+S`   | Single screenshot                       | `Alt+T`         | Thumbnail screenshot                 |
| `Alt+C`   | Continuous screenshot                   | `F7`            | IPTV panel                           |

## Version scope

v1.0.0 delivered the Chapter 10 baseline of the requirements document: local playback and file association, speed badge, tracks, properties, control bar, playlist, three screenshot modes, theme and language, settings and dual logs, Tab playback info OSD, IPTV import / management / playback / scheduled concurrent recording, container selection / stop-and-save / robustness, resolution adaptation, resume position (with 30-day expiry), and frameless window interactions.

v1.0.1 added: selection-based recording task actions (click row to select / click again to deselect, buttons by selection count, Open Folder requires a common directory), Desktop shortcut in file dialogs, Start on Boot setting, auto-loading all videos in the same folder, and left-button-only video double-click fullscreen.

v1.0.2 added: recording frequency (Once / Daily / Weekly / Custom with automatic roll-forward and task-list display), two-level group channel selection, optional ffmpeg all-audio-track recording with libmpv fallback, disabling playback buttons with no media, and disk space in GB.

v1.0.3 added: macOS 11+ support (Apple Silicon and Intel DMGs), cross-platform user data directories (Windows stays next to the EXE, macOS uses Application Support), cross-platform Chinese fonts and hiding Windows-only Start on Boot on macOS, and a bundled LGPL libmpv runtime with licenses for macOS.

v1.0.4 added: video-area double-click toggles play / pause (fullscreen via F11 and menu); the recording task list renders every field on one line with an ellipsis, splits Output into folder and file name, enables Open Folder on all tasks, and opens files from folder + name; continuous screenshot interval defaults to 60 seconds; seek and volume sliders use small round handles. macOS is no longer maintained from this version on; published v1.0.3 macOS assets remain available.

v1.0.5 added: clicking the progress bar with no media open is ignored; the taskbar icon minimizes the frameless window; the Recording Frequency column is 10 px wider and the Output File column correspondingly narrower; `Tracks → Subtitles → Secondary Subtitles` selects an embedded or external secondary subtitle rendered above the video; new files default to the first subtitle track with secondary subtitles off; dropping a subtitle onto the video area only adds it when a video is already open, otherwise the drop is ignored.

v1.0.6 added: media properties and the Tab info overlay now use MediaInfo; the properties report is split into MediaInfo-style sections with automatic wrapping and no horizontal scrollbar; right-clicking the video area opens a context menu with a Tracks submenu; in a normal window the playlist opens in a separate frameless panel to the right of the app instead of squeezing the video (maximized / fullscreen still use the docked panel); all filesystem paths are normalized to one separator style; log retention (1–365 days, default 30) is configurable in Settings and cleaned on startup and after saving; continuous screenshots follow the exact interval and skip duplicate frames.

v1.0.7 added: the properties report follows the PotPlayer reference layout — General / Video / Audio / Text / Menu stay strictly separated, fields and value spellings match the reference (hex IDs, duration to seconds, sized bit rates, stream sizes with percentages), internal counters are hidden while useful extra fields are kept; the Screenshot submenu in the right-click menu now follows the selected language; checkboxes and radio buttons show a check mark / dot instead of a solid filled indicator.

v1.0.8 added: the properties dialog is fixed at 480×600 and cannot be resized; the Help menu gains an Update entry that checks GitHub Releases in the background, offers to download the Windows x64 build next to the EXE and restart into it, with all prompts following the selected language; the File menu no longer lists channel-list import/export; channel-list export moves under the IPTV menu right below import; the IPTV menu entry "Show Recording Tasks" is renamed to "Recording Tasks" and "Show Channel Panel" to "Channel Panel"; the duplicate "New Recording Task" entry is removed from the IPTV menu (it remains inside the Recording Tasks window).

v1.0.9 added: the video right-click menu gains a Speed submenu and a Recording Tasks entry; the frameless floating playlist in a normal window now closes with one click from its title-bar X and uses a fixed 300 px width in both normal and fullscreen modes; MPEG Audio Layer 2 (MP2) tracks are reported as MPEG2 Audio instead of MP3 in both the control bar and the Tab info overlay.

v1.0.10 changed: the playlist no longer floats as a separate frameless window to the right in normal-window mode; it now stays docked inside the main window just like maximized mode, still 300 px wide and closable with one click. Entering and leaving fullscreen keeps the docked playlist visible.

v1.1.0 changed: the Browse buttons in the screenshot dialogs now match the Close button height; the app shows a system-tray icon on startup and Settings gains a Close behavior option (Minimize to tray by default, or Quit); opening an M3U/M3U8 file now imports every channel in the file and plays the first one instead of treating the playlist as a single track.

v1.1.3 changed: closing the window to the system tray now pauses playback if a video is playing; the tray icon tooltip shows the currently opened video name (falling back to the app name when nothing is open); and a periodic fallback keeps the seek bar in sync with the actual playback position in case mpv's time-position callback stalls on certain interlaced TS files.

Out of scope for the current version:

- P1: A/V sync, subtitle styling, recent files and playlist persistence, always-on-top, custom aspect ratio, instant recording, recording confirmation, channel sorting and toggle, external track removal / subtitle encoding UI, screenshot format output and JPG quality, OSD auto-hide, mixed-DPI multi-monitor follow, About dialog version details.
- The Settings screenshot-format option remains a placeholder; the screenshot engine always outputs PNG.
- Long term: picture-in-picture, sleep timer, auto-next episode, generic URL streams, EPG / catch-up, online m3u8 list fetching.

## Run from source

Python 3.10 or later is required.

```bash
python -m pip install -r requirements.txt
```

On Windows, place an LGPL-built `libmpv-2.dll` in `bin/`. On macOS, place `libmpv.2.dylib`, `libmpv.dylib`, and dependencies from the LGPL runtime into `bin/` (the app injects the dyld search path automatically). Then run:

```bash
python main.py
```

In source mode, Windows writes config and logs to the project root: `settings.ini`, `channels.json`, `recordings.json`, `log/`, `record/`. macOS source mode also writes to the project root; the packaged macOS app writes to `~/Library/Application Support/CXPurePlayer`.

## Packaging

Windows x64 single-file EXE with PyInstaller:

```bash
python -m PyInstaller --clean --noconfirm --distpath dist --workpath build build_tools/windows/build_x64.spec
```

The output is `dist/CXPurePlayer-v1.2.4-win-x64.exe`. The build script trims unused Qt binaries after `Analysis()`, keeping only QtCore / QtGui / QtWidgets and the qwindows, qico, qjpeg, qwebp, and style plugins. To keep the full Qt collection for troubleshooting, set `CXPUREPLAYER_KEEP_QT_ALL=1` before building.

The macOS app bundle must be built on macOS. No macOS builds are maintained from v1.0.4 on; the v1.0.3 spec and workflow steps remain in the repository for reference only.

## Project layout

```text
CXPurePlayer/
├── main.py                       # entry point
├── app/
│   ├── core/                     # playback, config, i18n, theme, scale, logs, screenshots, M3U, recording
│   ├── ui/                       # main window, playlist, IPTV, OSD, properties, settings, dialogs
│   └── resources/                # icon resources
├── build_tools/windows/          # Windows PyInstaller spec and version info
├── build_tools/macos/            # macOS spec (v1.0.3, unmaintained)
├── docs/                         # UI preview and requirements document
├── tests/                        # smoke tests and regression scripts
├── THIRD_PARTY_NOTICES.md        # third-party license notes
└── README.md                     # this file (English)
    README.zh-CN.md               # Simplified Chinese version
```

## License and third-party components

The project source is licensed under **LGPL-3.0-or-later** (see the root `LICENSE`; the GPLv3 text referenced by LGPLv3 is `LICENSE.GPL3`). The dependency combination is also LGPL: LGPL-built libmpv, LGPL FFmpeg components, PySide6 LGPLv3, and the PyInstaller bundling exception. See `THIRD_PARTY_NOTICES.md` and section 6.6 of `CXPurePlayer-需求规格与设计方案.md`.

Key components:

- [libmpv](https://mpv.io/) — playback, tracks, media info, and recording core
- [PySide6 / Qt](https://doc.qt.io/qtforpython/) — GUI
- [PyInstaller](https://pyinstaller.org/) — single-file packaging

Recording third-party IPTV streams must comply with local laws and channel copyright.
