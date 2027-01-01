# Organize

A file explorer for Windows that stops your downloads from piling up.

When you download something, Organize asks: **temporary or keep?** Temporary files get a
countdown, and when the time is up it asks whether to delete them. Nothing is ever deleted
without your approval.

<img src="docs/explorer.png" alt="Organize showing the Downloads folder, with the days left on temporary files" width="840">

## Install

1. Download **[Organize-Setup.exe](https://github.com/MhmdAbuQutah/organize/releases/latest/download/Organize-Setup.exe)**.
2. Open it and follow the steps. You don't need administrator rights or any other software.
3. Open **Organize** from the Start menu.

Windows may say "Windows protected your PC", because the installer is not signed with a paid
certificate. Choose **More info**, then **Run anyway**.

Works on Windows 10 (version 1809 or newer) and Windows 11, 64-bit.

## What you can do

### Decide once, when a file arrives

<img src="docs/question.png" alt="The question about three new downloads" width="450">

About 20 seconds after a download finishes, Organize asks about it. Files that arrive together
get one question. Choose **Temporary** and a number of days, or **Keep**. If you don't
answer, it asks once more two days later, then keeps the file.

### Organize a messy folder

<img src="docs/organize.png" alt="The Downloads folder shown as stacks, each with the place it goes to" width="840">

Choose **Organize a folder**, then Downloads, Desktop or Documents. Its loose files appear as
stacks: files that were downloaded together, files with similar names, and the rest by type.
Nothing moves until you press **Organize**.

- Pictures go to `Pictures\From Downloads`, videos to `Videos\From Downloads`, and PDFs, Word, Excel
  and PowerPoint files to `Documents\From Downloads`. Archives go into an `Archives` folder right there.
- Files that were downloaded together stay together in one folder right there, such as
  `Downloads\Arrived 2026-12-31`, whatever their types. If they have nothing to do with each other,
  press **Separate** on that stack, and they are sorted like all the others.
- Folders, programs and everything else stay where they are.
- **Put everything back** returns the files to where they were, even days later.

### Sort any other folder

<img src="docs/sort.png" alt="The preview before sorting a folder" width="540">

Open a folder and choose **Sort this folder**, by type or by month. You see where every file
will go before anything moves, and you can undo it afterwards. In Downloads, Desktop and Documents,
right-click an empty spot to find it.

### Clear out duplicates

**Duplicates** finds files with exactly the same content, even under different names. It shows
the folder of every copy and says whether they are in the same one. You choose which copies go, and
one always stays.

### Use it as your file explorer

Copy, move, rename, drag and delete as usual. Right-click a file and choose
**Mark as temporary** to give it a countdown.

## Good to know

- **It keeps running when you close the window**, so that it notices new downloads. Its icon is
  beside the clock: right-click it and choose **Quit** to stop it.
- **To start it with your computer**, turn on **Settings > Start with Windows**.
- **Deleted files go to the Recycle Bin.** Restore them from there; Undo does not bring them back.
- **Games and programs are left alone** in folders with usual names, such as `Program Files`,
  `Games` or `SteamLibrary`. A game in any other folder is not recognised, so don't sort that folder.
- **Your files stay private.** Organize does not use the internet. Your answers are saved only on
  your computer, in the `.organize` folder in your user folder.

## Update or remove

- **Update:** quit Organize, then download and open the newest installer. Your answers are kept.
- **Remove:** quit Organize, then uninstall it in **Windows Settings > Apps**. Your files stay
  where they are. You can also delete the `.organize` folder.

## For developers

Python 3.12 and PySide6. To build the program into `App\Organize.exe`:

    powershell -ExecutionPolicy Bypass -File source\build\build.ps1

To run the tests:

    cd source\code
    ..\.venv\Scripts\python.exe -m unittest discover -s ..\tests

To publish a new version, raise the number in `source/build/version.txt` and push to `main`.
GitHub then tests it, builds the installer and adds it to the releases.
