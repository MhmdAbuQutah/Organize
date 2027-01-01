# organize

A file explorer for Windows that keeps downloads organized.

- Browse, copy, move, rename and delete files as in File Explorer.
- New files from the internet: it asks whether they are temporary or to keep, and
  asks again when a temporary file's time is up.
- Sort a folder by type or month, with a preview first and undo afterwards.
- Find identical files and choose which copies go.

Nothing is deleted without your approval, and deleted files go to the Recycle Bin.
Files in program and game folders are not moved, renamed or deleted. These folders are
recognised by name ("Games", "SteamLibrary", "Program Files"...), so a game in another
folder is not recognised.

## Run

Build it once (below), then open `App\organize.exe`. Keep everything in the `App` folder together.
Closing the window leaves it watching from the notification area; choose Quit there to stop.

Answers are kept in `.organize\state.json` in your user folder, with an error log beside it.

## Build

Needs Python 3.12. Quit the app first.

    powershell -ExecutionPolicy Bypass -File source\build\build.ps1

## Tests

    cd source\code
    ..\.venv\Scripts\python.exe -m unittest discover -s ..\tests

They use temporary files only. A few small `organize-test-...` files go to the Recycle Bin.

## Folders

- `App`: the finished program, made by the build and not stored in the repository. This is all
  you need to use it or give it to a friend.
- `source`: only needed to change the program.
  - `code`: `app.py` starts it, `core.py` remembers the answers, `engine.py` moves and sorts
    files, `ui` is the windows.
  - `build`: makes `App` from the code. `make_icon.py` draws the icon.
  - `tests`: checks everything.
  - `.venv`: the Python tools it needs, installed automatically.
