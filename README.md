# smartrename

Renames music, movies, TV episodes, videos, photos and PDFs using what is inside
each file. It shows a preview first and changes nothing until you say so. Every
batch can be undone. See `CHANGELOG.md` for what is new.

Three commands:

| Command | What it does |
|---------|--------------|
| `smartrename-gui` | The window. Browse folders, press Scan, review names, rename. |
| `smartrename` | The same thing from the terminal. |
| `smartrename-watch` | Renames new files in folders you choose, by itself. |

## Install (Linux Mint)

    sudo apt install pipx ffmpeg python3-tk
    pipx ensurepath          # log out and back in once after this
    unzip smartrename_v0_5_0.zip
    pipx install --force ./smartrename
    smartrename-gui --install-launcher    # adds it to the applications menu

Optional extras, each for one feature:

    sudo apt install libchromaprint-tools           # identify songs that have no tags
    sudo apt install tesseract-ocr poppler-utils    # read scanned PDFs
    sudo apt install libimage-exiftool-perl         # dates of HEIC and RAW photos
    pipx inject smartrename pillow-heif             # (alternative for HEIC photos)

`ffmpeg` is only used to read the recording date of home videos.

## The window

    smartrename-gui              # opens on the last folder you used
    smartrename-gui ~/Downloads  # opens on a folder

**Nothing is scanned until you press Scan** (or F5). Choosing a folder, ticking
options, dropping files, renaming and undoing never start a scan on their own.

- **Scan and Cancel:** results appear as they are found. Cancel (or Esc) stops
  at once and keeps what was found so far.
- **Folders:** the left side is a folder browser. Click a folder to open it, then
  press Scan. Use the arrow buttons (back, forward, up, home), type a path in the
  box, or pick from the recent list. A dot after a folder name means it is watched.
- **Drag and drop:** drag a folder or some files from the file manager onto the
  window, then press Scan.
- **File types:** ticking or unticking Music, Videos, Photos or PDFs after a scan
  only changes what is shown. Nothing is read again. A type you didn't tick when
  scanning needs another Scan.
- **Review:** untick any file you don't want touched, or double-click a new name to
  type your own. Click Rename. Undo last batch shows exactly what it will reverse
  before it does anything.
- **Guesses:** a name that is only a guess is shown in amber and starts unticked.
  See below.
- **Big folders:** 2,000 rows are shown at a time. A "Show more" button appears for the rest.
- **Shortcuts:** F5 scan, Esc cancel, Ctrl+O open, Ctrl+L type a path,
  Alt+Left/Right/Up back/forward/up, Space tick or untick, Ctrl+, settings.
  Help > Keyboard shortcuts shows them all.

## Guesses

Some names are sure: a tag, a date, a clear filename. Others are guesses: a PDF
title picked because its text is the biggest, a title read by OCR, a loose match
on TMDB, a weak match by sound, or anything an AI suggests. Guesses are shown in
amber, start unticked, and say "(a guess: check it)". Tick the ones you agree with
or double-click to fix them. In the terminal, `--apply` leaves guesses alone unless
you add `--guesses`. The watcher leaves them alone too, unless you switch that on in
Watch > Manage watched folders.

## Name templates

Settings > Names lets you choose the format for each type. Leave a box blank for
the default. A live example shows the result as you type.

| Type | Default | Fields |
|------|---------|--------|
| Music | `{artist} - {title}` | artist, title, album, albumartist, track, year |
| Movies | `{title} ({year})` | title, year |
| TV episodes | `{show} - {season_episode} - {episode_title}` | show, season_episode, season, episode, episode_title |
| Photos | `{datetime}` | datetime, date, time, year, month, day |
| Phone/camera videos | `{datetime}` | same as photos |
| PDFs | `{title}` | title |
| AI suggestions | `{title}` | title |

If a field is missing, it and its brackets or dashes are dropped, so
`{title} ({year})` becomes just `Title` when there is no year. Numbers can be
padded: `{show} {season}x{episode:02d}` gives `The Office 3x05`.
For one run in the terminal: `smartrename ~/Videos --template "movie={title} [{year}]"`.
Two songs with the same name are told apart by album (`Artist - Title (Album)`) before they are numbered.

## Sorting into folders

Off by default. Settings > Folders turns on sorting renamed files into folders
inside the folder you scan, for example `Arijit Singh/Aashiqui 2/` for music or
`The Office/Season 03/` for episodes. Each type has its own folder template, and
blank means no folder for that type. Undo moves files back and removes the
folders it made. In the terminal: `--organize`.

## Subtitles and lyrics

When a video or song is renamed, files that go with it are renamed too, like
`Movie.srt`, `Movie.en.srt` (also `.sub .idx .ass .ssa .vtt .sup`) and `Song.lrc`.
A subtitle belongs to the video with the longest matching name. They move together
in the preview and in undo. The watcher also renames a subtitle that arrives after
its video was already renamed. Turn it off in Settings > Lookups, or with `--no-subs`.

## Watching folders

Pick which folders are watched: tick **Watch this folder** in the toolbar, or open
Watch > Manage watched folders to add, remove, switch off, or include subfolders.
Switching a folder off keeps it in the list.

- Only files that arrive after you switch a folder on are touched. Files already
  there are left alone.
- A file is renamed only after it has stopped changing, so half-downloaded files
  are safe. Names ending in `.part` or `.crdownload` are ignored until the browser
  renames them.
- It sleeps until Linux reports a change in a watched folder, skips folders that
  haven't changed, and runs at low CPU and disk priority, so it barely uses the
  machine when nothing is happening.
- It runs in one of two ways. While the window is open (it starts by itself when you
  watch your first folder), or in the background. When you close the window with the
  watcher running it asks whether to keep going in the background.
- Start it at login with Watch > Start the watcher when I log in.
- Watched renames appear in the activity log and can be undone with Undo last batch.
- Songs with no tags and scanned PDFs are left alone by the watcher, because
  identifying them is slow.
- Subfolders of system folders are never watched.

From the terminal:

    smartrename-watch add ~/Downloads     # start watching (-r for subfolders)
    smartrename-watch off ~/Downloads     # switch off, keep in the list
    smartrename-watch list
    smartrename-watch run                 # watch in this terminal, Ctrl+C to stop
    smartrename-watch autostart on        # start at login
    smartrename-watch status | stop | log

## Songs with no tags, and scanned PDFs

Both are slow on an older computer, so they only run when you ask.

- **Identify by sound:** after a scan, songs with no tags show a note, and an
  **Identify by sound** button appears. Select some songs and press it (with
  nothing selected it does them all, after asking). Needs a free AcoustID key
  (acoustid.org/new-application, pasted in Settings > Lookups) and
  `libchromaprint-tools`. It listens to 45 seconds of each song. A weak match is a guess.
  Settings > Lookups can also write the found title, artist and album into the song's
  tags. That edits the song file itself, and Undo can't reverse the tags.
- **Read scanned PDFs:** a PDF that is only a picture shows a **Read scanned PDFs**
  button. It reads page 1 with OCR (`tesseract-ocr poppler-utils`). The result is a guess.
- Terminal: `--identify` and `--ocr`.

## Movie and TV titles

For official titles, show names and episode titles, get a free key at themoviedb.org
(Settings > API) and paste it in Settings > Lookups. You can also choose the language
(for example `hi-IN`). Without a key, names come from the filename alone. Answers are
remembered, a whole season costs two requests, and a service that keeps failing is
left alone for a while so scans don't stall.

## AI suggestions

Off by default, and **never part of a scan**. Switch it on in Settings > AI, then a
**Suggest names with AI** button appears after a scan when some files couldn't be named.
Pressing it shows exactly what will be sent and to whom, and asks first:

- the file names;
- for photos, a small copy of the picture;
- for PDFs, text from page 1, but only if you allowed that in Settings > AI.

The names it suggests are guesses, so they come back unticked. There is a limit per
run and a daily limit shared by everything that uses your key through Smart Rename.

Set it up in Settings > AI:

- **Anthropic:** paste your API key. Leave Base URL blank.
- **OpenAI-compatible** (Groq, Gemini, Ollama and others): paste the key, a Base URL
  such as `https://api.groq.com/openai/v1`, and a model name from that provider.
  Photos need a model that can read images.

Only `https://` addresses work (plain `http://` only for your own computer). Redirects
are not followed, and a key from the environment is only sent to the provider it belongs to.
In the terminal, AI is used only when you add `--ai`. Watched folders use it only if you
allow it and allow guesses.

## Speed on older computers

- What was found inside each file is remembered (in `~/.cache/smartrename`), so
  scanning the same folder again is fast. Changed files are read again.
- Common movie and episode filenames are read by a small built-in parser. The heavy
  guessit library only loads for unusual names, like anime releases.
- Scans, the watcher and helper programs run at low priority.
- Photos are shrunk before being sent to an AI, and PDFs are read from page 1 only.
  PDFs over 150 MB are skipped.
- Recursive scans skip folders like `node_modules` and stop at 50,000 files.
- Everything runs in one process. There is no background service unless you start the watcher.

## Terminal

    smartrename ~/Downloads              # preview only
    smartrename ~/Downloads --apply      # rename for real (guesses are left alone)
    smartrename ~/Downloads --ask        # preview, then ask y/N
    smartrename -r ~/Music --types music # include subfolders, music only
    smartrename ~/Music --organize --identify
    smartrename ~/Pictures --ai          # allow AI suggestions for this run
    smartrename --undo                   # shows the last batch, asks, then reverses it

Other options: `--guesses`, `--yes` (with `--undo`), `--offline`, `--no-subs`,
`--template TYPE=TEMPLATE`, `--config` (prints the settings file location).

## Applications menu and Thunar

    smartrename-gui --install-launcher    # or Help > Add to the applications menu
    smartrename-gui --remove-launcher

For a right-click action, use your own paths from `which smartrename` and `which smartrename-gui`:

1. In Thunar: Edit > Configure custom actions > the + button.
2. Name: `Smart Rename`. Command:

        xfce4-terminal -x /home/YOU/.local/bin/smartrename --ask %F

   Appearance Conditions: tick every file type and Directories.
3. For the window, add a second action with the command below and tick only Directories:

        /home/YOU/.local/bin/smartrename-gui %f

## Keeping it on GitHub

The folder in the zip is ready to be a repository (it has a `.gitignore`). Make an
empty repository on github.com, choose a licence there, then:

    cd smartrename
    git init && git add . && git commit -m "Smart Rename"
    git branch -M main
    git remote add origin https://github.com/YOU/smartrename.git
    git push -u origin main

After that, install and update with:

    pipx install git+https://github.com/YOU/smartrename.git
    pipx upgrade smartrename

Change `version` in `pyproject.toml` (and `smartrename/__init__.py`) when you push a
new version, so the upgrade notices it.

## Tests

    cd smartrename
    python3 -m unittest discover -s tests -t .

The window tests need a screen and are skipped without one. They open real windows,
so don't touch the mouse while they run.

## Files it keeps

- Settings: `~/.config/smartrename/config.json` (readable only by you, because it can hold API keys)
- Undo history, watcher log and error log: `~/.local/share/smartrename/`
- Scan memory and lookup memory: `~/.cache/smartrename/` (safe to delete)

## Not built yet

OCR beyond page 1, undoing tag changes, and running several online lookups at once.
