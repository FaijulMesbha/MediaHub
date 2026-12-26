# MediaHub

MediaHub is a local video library GUI written in Python 3 with Tkinter. It scans configured video folders, lists the videos found, and plays or resumes them through Celluloid (mpv), remembering where you left off and keeping a short watch history.

## Features

- Scans configured library locations recursively for video files (mp4, mkv, avi, webm, mov, and other common extensions).
- Groups videos into folders with natural (numeric-aware) sorting.
- Search box that filters the video tree as you type.
- Resume tracking: reads mpv's `watch_later` files to show the resume position of each video, plus a "Continue watching" section for videos in progress.
- Watch history: remembers the last played video and the 20 most recent ones in `state.json`.
- Launches Celluloid in a new window; can play a video from the start instead of resuming.
- Shuffle: plays a whole folder (or everything) in shuffled order as a playlist.
- Config persistence: library locations are saved to the config file and restored on startup.
- Command-line use: passing video file arguments plays them directly with Celluloid instead of opening the GUI.

## Requirements

- Python 3 with Tkinter.
- Celluloid (mpv) installed on Linux.
- An XDG desktop session.

## Usage

Start the GUI with:

```sh
./MediaHub-linux
```

or directly:

```sh
python3 mediahub.py
```

Library locations are managed in the app (Add/Remove location); they are persisted to `~/.config/mediahub/config.json`. The initial default location comes from `DEFAULT_LOCATIONS` in the source and is editable there or via the config file.

You can also play files directly:

```sh
python3 mediahub.py /path/to/video.mp4
```

## Files

- `mediahub.py` — the application.
- `MediaHub-linux` — launcher script.
- `README.md` — this file.

## Data

- Config: `~/.config/mediahub/config.json`
- Watch state: `~/.local/share/mediahub/state.json`
- mpv resume data: `~/.config/mpv/watch_later`

All of these live outside the repository and are never committed.

## Notes / limits

- Linux/Celluloid-specific: playback relies on the Celluloid binary (`/usr/sbin/celluloid` or one found on `PATH`); there is no fallback player.
- Resume positions are only known for videos mpv has written a `watch_later` file for (position must be at least 1 second).
- The GUI is Tkinter-based; no web or remote access.
## License

MIT — see [LICENSE](LICENSE).
