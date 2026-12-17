# YT to MP3

A small Windows app (desktop GUI and command line) that turns YouTube videos, Shorts, playlists and channels into MP3 files (with title, artist and cover art) or lossless WAV files. It's built on [yt-dlp](https://github.com/yt-dlp/yt-dlp) and FFmpeg, and both ship with the app, so there's nothing extra to install.

## Quick start

| You have | Do this |
| --- | --- |
| `YT to MP3.exe` | Double-click it. |
| The source code | Double-click `run.bat`. On first run it creates `.venv` and installs the dependencies. You need Python 3.10 or newer. |

Paste one or more links, pick a format and quality (MP3 at 128–320 kbps, or WAV) and press **Convert**. You can also press **Ctrl+Enter**.

### Desktop app features

- **MP3 or WAV.** WAV is uncompressed 16-bit PCM, about 10 MB per minute. Title and artist tags are kept, but WAV files can't hold cover art.
- **Skip songs already in the folder.** This is on by default, so running a playlist again only downloads new videos.
- **Retry failed.** After a run with errors, this button puts only the failed links back in the box and runs them again.
- **Full playlists and channels.** Turn this option on to download every video behind a playlist, `@handle`, or `/channel/` link.
- The taskbar button flashes when a long batch finishes while the app is in the background.
- The app remembers your folder, quality and options in `%APPDATA%\YT2MP3\settings.json`.

## Command line

```
yt2mp3-cli.exe URL [URL ...] [options]
run.bat --cli URL [URL ...] [options]      (from source)
```

| Option | Meaning |
| --- | --- |
| `-o, --output DIR` | Output folder. The default is `%USERPROFILE%\Music\YouTube MP3`. |
| `-f, --format {mp3,wav}` | Audio format. The default is `mp3`. |
| `-q, --quality {128,192,256,320}` | MP3 bitrate in kbps. The default is 192. It's ignored for WAV. |
| `--playlist` | Download every video when a link points to a playlist or channel. |
| `-i, --input-file FILE` | Read links from a text file, one per line. Lines starting with `#` are ignored. Use `-` for stdin. |
| `--overwrite` | Download again even when the file already exists. |
| `--no-thumbnail` / `--no-metadata` | Don't embed cover art, or don't embed tags. |

Exit codes: `0` means success, `1` means some links failed, `2` means bad input, and `130` means cancelled.

## Development

```powershell
.\setup.bat                                        # create .venv + install deps
.venv\Scripts\python.exe -m unittest discover -s tests -v
.\build.ps1                                        # builds dist\YT to MP3.exe and dist\yt2mp3-cli.exe
```

Project layout:

- `yt2mp3_app/core.py`: URL validation and the yt-dlp/FFmpeg conversion pipeline. It reports progress through events.
- `yt2mp3_app/gui.py`: the Tkinter desktop app.
- `yt2mp3_app/cli.py`: the command-line interface.
- `vendor/qjs.exe`: the QuickJS runtime that yt-dlp uses to solve YouTube's player challenges.

If downloads suddenly start failing, YouTube has usually changed something. Update yt-dlp with `.venv\Scripts\python.exe -m pip install -U yt-dlp yt-dlp-ejs`, then rebuild.

Only download content you have the right to download.
