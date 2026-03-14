# drive-recorder

Automatically record videos from Google Drive by playing them at configurable speed and capturing the stream locally using [Playwright](https://playwright.dev/) + MediaRecorder API.

## Features

- Captures video + audio directly from Google Drive's player
- Configurable playback speed (default 2x)
- Parallel recording (up to 6 simultaneous videos)
- Auto-converts `.webm` to `.mp4` with ffmpeg
- Persistent Google session (login once)
- Test mode for quick validation

## Requirements

- Python 3.10+
- [ffmpeg](https://ffmpeg.org/) (for `.webm` → `.mp4` conversion)

## Setup

```bash
# Windows
setup.bat

# Or manually
pip install playwright aiohttp
python -m playwright install chromium
```

## Usage

1. Add your Google Drive video links to `links.txt` (one per line):
   ```
   https://drive.google.com/file/d/abc123/view | My Video
   ```

2. Run the recorder:
   ```bash
   python grabar.py
   ```

3. On first run, a browser will open for Google login. After that, the session is saved.

### Options

| Flag | Description |
|---|---|
| `--test` | Record only the first video for 60 seconds |
| `--login` | Re-authenticate with Google |

## Configuration

Edit the constants at the top of `grabar.py`:

| Variable | Default | Description |
|---|---|---|
| `VELOCIDAD` | `2.0` | Playback speed |
| `MAX_PARALELO` | `6` | Max concurrent recordings |
| `CARPETA_SALIDA` | `grabaciones` | Output folder |
| `TIMEOUT_VIDEO_MS` | `3h` | Max recording time per video |
