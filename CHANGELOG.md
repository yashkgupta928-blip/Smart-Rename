# Changes

## 0.5.0

Built from 0.4.0, with the best parts of 0.4.1 added.

### From 0.4.1
- **Safer renames.** A name that is taken at the last moment is never overwritten.
  Settings are written private from the first byte. A damaged settings file is kept as `config.json.bad`.
- **Safer undo.** Undo shows what it will reverse before it does anything. A damaged line in the
  history costs one batch, not all of them. A move that can't be undone yet stays in the history.
  The window, terminal and watcher share the history without stepping on each other.
- **Guesses.** A name that is only a guess (a title picked by size, an OCR result, a loose TMDB or
  sound match, an AI suggestion) is shown in amber and left unticked. `--apply` and the watcher leave
  guesses alone unless you allow them.
- **AI on a button.** Scans never contact an AI. A "Suggest names with AI" button says what it will
  send and to whom, every time. PDF text is off unless you allow it. There is a daily limit shared by
  everything that uses your key. Only https addresses are used, redirects are not followed, and a key
  from the environment is only sent to the provider it belongs to.
- **Photo dates from names** like `IMG_20240131_142530.jpg` and `Screenshot from 2024-01-31 14-25-30.png`,
  plus HEIC and RAW photos (needs `exiftool`, or `pillow-heif` for HEIC).
- **PDF titles** use the largest text on page 1 before falling back to the first line.
- **TMDB** also gives official show names and episode titles, in the language you choose. Results are
  remembered, a season costs two requests, and a failing service is left alone for a while.
- **Subtitles** that arrive after their video was renamed follow it. A subtitle belongs to the longest matching name.
- **Recursive scans** refuse system folders, skip folders like `node_modules`, and stop at 50,000 files.
- **A log file** (`smartrename.log`) for problems that would otherwise vanish.
- **Tests.** 221 of them. They were written fresh for this code, because 0.4.1's tests were tied to its internals.

### Also new
- Two songs with the same name are told apart by album before they are numbered.
- Number formats in templates work even when a number is missing (`{track:02d}`).
- The window code is split into `gui.py`, `gui_dialogs.py` and `gui_theme.py`.
- The watcher skips folders that haven't changed since last time.

### Kept from 0.4.0
Manual Scan and Cancel, results as they are found, the scan memory, the fast filename parser,
folder sorting, OCR and sound identification on request, tag writing, the applications-menu launcher,
and the quiet low-priority watcher.

### Left out of 0.4.1
Its Nemo (Cinnamon) action files, which don't suit XFCE, and its habit of loading the heavy guessit
library for every file. It also scanned automatically, which 0.4.0 doesn't.
