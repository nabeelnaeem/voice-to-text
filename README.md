# Voice to Text

A small Windows app that turns voice messages into text on your own PC, using [faster-whisper](https://github.com/SYSTRAN/faster-whisper) and the Whisper large-v3 model. Your audio is never uploaded.

- Drag and drop files or a folder, sorted oldest first
- Click a row or a sentence to hear it
- Search the messages by keyword
- Words Whisper was unsure about are marked in orange
- Your own list of names and words as spelling hints
- Copy one message, copy all, or save as .txt

## Requirements

| | |
|---|---|
| System | 64-bit Windows 10 or 11 (tested on Windows 11) |
| Python | 3.13, 64-bit, from [python.org](https://www.python.org/downloads/), with the `py` launcher |
| Graphics card | Recommended: NVIDIA with about 6 GB of free video memory and a recent driver (tested on an RTX 4060 Ti 16 GB) |
| Memory | 16 GB recommended |
| Disk | About 8 GB free |
| Internet | For setup and the first run only |

No separate CUDA or ffmpeg install is needed. Without a suitable NVIDIA card the app runs on the processor. That works, but is much slower.

The Python packages are listed in `requirements.txt` and installed by the setup file.

## Install

1. Download the code: **Code > Download ZIP** and extract it, or run `git clone https://github.com/nabeelnaeem/voice-to-text.git`.
2. Double-click `setup.bat`. It downloads about 1.5 GB of packages and creates a **Voice to Text** shortcut in the folder.
3. Double-click **Voice to Text**. The first run downloads the model, about 3 GB.

If you move the folder, run `setup.bat` again.

## Use

1. Drop in audio files or a folder (ogg, opus, mp3, m4a, wav). A folder adds the files directly inside it, not in its subfolders.
2. Click a row to hear the whole message, or a sentence to hear it from there. Click again to stop.
3. Type in the search box (Ctrl+F) to show only messages with those words. With several words, a message must have all of them. Esc clears it.
4. Use **Copy**, **Copy all** or **Save as .txt** to take the text elsewhere. **Copy all** and **Save as .txt** always include every message, even during a search.

**Orange underlined words** are ones Whisper was unsure about. Playback starts a second before them. Treat them as hints: a marked word can be right, and a wrong word can go unmarked.

**Names and words** on the right are spelling hints, one per line, saved in `words.txt`. Keep the list fairly short: Whisper only reads roughly the first 150 words.

**Dates** are each file's modified date. For downloaded messages that is often when the file was saved, not when it was sent.

**Language** is English. To change it, edit both `language="en"` values in `engine.py`.

## Privacy

Audio files are only ever read, never changed, and nothing is uploaded. While a message plays, a copy sits in the Windows temp folder. It is removed when the app closes.

## Troubleshooting

- The line under the title says whether the graphics card or the processor is in use, and why if it is the processor. If it should be the card, update the NVIDIA driver first.
- `av` is pinned because version 19 does not work with faster-whisper 1.2.1.

## License

[MIT](LICENSE)
