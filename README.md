# YT to MP3

Convert YouTube videos, Shorts and playlists into **MP3** or **WAV** files, with one click, on Windows. Songs are saved under their real name with the correct artist, album, year and album cover.

![YT to MP3 screenshot](docs/screenshot.png)

## Install (1 minute, nothing else needed)

1. **[Download YT-to-MP3.exe](https://github.com/Elad-Shadman/yt-to-mp3/releases/latest/download/YT-to-MP3.exe)** (about 60 MB).
2. Move it somewhere handy, such as your Desktop, and **double-click it**.
3. Windows will probably show a blue **"Windows protected your PC"** box. That's because the app is new and isn't code-signed, not because something is wrong. Click **More info**, then **Run anyway**. You only have to do this once.

The first launch can take about 10 seconds. After that it opens faster.

You don't need to install Python, FFmpeg or anything else, because everything is inside the one file. It works on Windows 10 and 11.

## How to use it

1. Copy a YouTube link (from the address bar, or Share → Copy link).
2. In the app, press **Paste**, or click the box and press **Ctrl+V**. You can paste several links, one per line.
3. Pick **MP3** (choose a quality) or **WAV**, and press **Convert**.

Your songs are saved to **Music → YouTube MP3**. Press **Open folder** to see them, or **Browse…** to choose a different folder.

**Updates are automatic.** Once a day the app checks for a new version. When there is one, a notice appears at the top: press **Update now**, and the app downloads the new version, checks it, and restarts. You can also press **Check for updates** at any time.

To uninstall, delete `YT-to-MP3.exe`. Your settings are in `%APPDATA%\YT2MP3`, and you can delete that folder too.

<div dir="rtl">

## התקנה בעברית

1. **[להורדת YT-to-MP3.exe](https://github.com/Elad-Shadman/yt-to-mp3/releases/latest/download/YT-to-MP3.exe)** (כ-60MB).
2. שמים את הקובץ איפה שנוח, למשל בשולחן העבודה, ו**לוחצים עליו פעמיים**.
3. אם Windows מציג חלון כחול **"Windows protected your PC"**, לוחצים **More info** ואז **Run anyway**. זה קורה כי האפליקציה חדשה ולא חתומה, לא כי יש בה בעיה, וצריך לעשות את זה רק פעם אחת.

אין צורך להתקין שום דבר נוסף. מעתיקים קישור מיוטיוב, לוחצים **Paste**, בוחרים MP3 או WAV ולוחצים **Convert**. השירים נשמרים בתיקייה **Music ← YouTube MP3**.

האפליקציה מזהה את השיר לפי הכותרת ושומרת אותו בשם האמיתי שלו, עם האמן, האלבום, השנה ועטיפת האלבום הנכונים.

**עדכונים:** פעם ביום האפליקציה בודקת אם יש גרסה חדשה. כשיש, מופיעה הודעה בראש החלון. לוחצים **Update now**, והאפליקציה מתעדכנת ונפתחת מחדש לבד.

</div>

## Command-line version

There's also [`yt2mp3-cli.exe`](https://github.com/Elad-Shadman/yt-to-mp3/releases/latest/download/yt2mp3-cli.exe) for scripts and terminals. See [Command line](#command-line) below.

### Desktop app features

- **Real song names and tags.** The YouTube title is looked up on [MusicBrainz](https://musicbrainz.org), a free music database. "Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)" is saved as `Rick Astley - Never Gonna Give You Up.mp3`, with album *Whenever You Need Somebody*, year 1987 and the real album cover. A match is used only when the song name and artist clearly agree, and remixes or live versions are never mixed up with the original. If nothing is found, or MusicBrainz is busy, the song is saved with a cleaned-up YouTube title. You can turn this off with the last checkbox.
- **MP3 or WAV.** WAV is uncompressed 16-bit PCM, about 10 MB per minute. Title and artist tags are kept, but WAV files can't hold cover art.
- **Skip songs already in the folder.** This is on by default, so running a playlist again only downloads new videos.
- **Retry failed.** After a run with errors, this button puts only the failed links back in the box and runs them again.
- **Full playlists and channels.** Turn this option on to download every video behind a playlist, `@handle`, or `/channel/` link.
- The taskbar button flashes when a long batch finishes while the app is in the background.
- The app remembers your folder, quality and options in `%APPDATA%\YT2MP3\settings.json`.
- Shortcuts work in any keyboard layout: Ctrl+V/C/X/A/Z, and Ctrl+Enter to start. Right-click the boxes for an edit menu.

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
| `--no-identify` | Keep YouTube's title and tags instead of looking the song up. |
| `--overwrite` | Download again even when the file already exists. |
| `--no-thumbnail` / `--no-metadata` | Don't embed cover art, or don't embed tags. |

Exit codes: `0` means success, `1` means some links failed, `2` means bad input, and `130` means cancelled.

## Run from source

This needs Python 3.11 or newer (the current yt-dlp requires it). Double-click `run.bat`. On first run it creates `.venv` and installs the dependencies.

## Development

```powershell
.\setup.bat                                        # create .venv + install deps
.venv\Scripts\python.exe -m unittest discover -s tests -v
.\build.ps1                                        # builds dist\YT to MP3.exe and dist\yt2mp3-cli.exe
```

### Dependencies and lockfiles

- `requirements.txt` and `requirements-build.txt` list the minimum versions. `setup.bat` and `build.ps1` install from these, so you always get the newest yt-dlp, which matters because YouTube changes often.
- `requirements.lock` and `requirements-build.lock` pin exact versions with hashes. CI installs from `requirements.lock`, so a test run is reproducible. To install the exact pinned set yourself:

  ```powershell
  .venv\Scripts\python.exe -m pip install --require-hashes -r requirements.lock
  ```

- After changing a `requirements*.txt` file, or to pick up a new yt-dlp, regenerate the lockfiles with [uv](https://docs.astral.sh/uv/):

  ```powershell
  uv pip compile requirements.txt --generate-hashes --universal --python-version 3.11 -o requirements.lock
  uv pip compile requirements-build.txt --generate-hashes --universal --python-version 3.11 -o requirements-build.lock
  ```

### Continuous integration

`.github/workflows/ci.yml` runs the unit tests on every push to `main` and on every pull request, on Windows and Ubuntu with Python 3.11 and 3.13. The tests need no network access and don't download anything from YouTube.

`.github/workflows/yt-dlp-release.yml` keeps the released app working when YouTube changes. Once a day (05:17 UTC) it checks PyPI for a newer yt-dlp. When there is one, it:

1. regenerates both lockfiles, upgrading only `yt-dlp` and `yt-dlp-ejs`,
2. bumps the patch version (for example 1.3.0 to 1.3.1) in `yt2mp3_app/__init__.py` and `version_info.txt`,
3. runs the tests and `build.ps1` on Windows and checks that the built CLI reports the new version,
4. commits to `main`, tags `vX.Y.Z` and publishes a release with `YT-to-MP3.exe`, `yt2mp3-cli.exe` and `SHA256SUMS.txt`, which the app's updater then offers to users.

Nothing is pushed unless the tests and the build pass. If `main` changed while the workflow ran, the push fails and the next day's run tries again. To run it by hand, open **Actions > Release on new yt-dlp > Run workflow**; tick **force** to publish a release even when yt-dlp is already current. The helper commands it uses are in `tools/release_tools.py`.

Project layout:

- `yt2mp3_app/core.py`: URL validation and the yt-dlp/FFmpeg conversion pipeline. It reports progress through events.
- `yt2mp3_app/gui.py`: the Tkinter desktop app.
- `yt2mp3_app/cli.py`: the command-line interface.
- `yt2mp3_app/identify.py`: title cleanup and the MusicBrainz lookup.
- `yt2mp3_app/updater.py`: update check and self-update. It checks the download against the release's `SHA256SUMS.txt`, then swaps the exe and restarts. Each release must include `YT-to-MP3.exe` and `SHA256SUMS.txt`.
- `vendor/qjs.exe`: the QuickJS runtime that yt-dlp uses to solve YouTube's player challenges.

If downloads suddenly start failing, YouTube has usually changed something. Update yt-dlp with `.venv\Scripts\python.exe -m pip install -U yt-dlp yt-dlp-ejs`, then rebuild.
