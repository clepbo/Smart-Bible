# Smart Bible

Find the verse the preacher means, fast, and put it on screen.

Type a reference (`jn 3 16`, `1 cor 13:4-7`), a quote from any translation
(`love is patient`, `charity suffereth long`), a story (`the prodigal son`,
`Peter denies Jesus`) or just what the sermon is about (`God's plans to prosper us`).
Press **Enter** and the passage goes on the projector.

Since version 0.2, Smart Bible is a complete Bible presentation program with its
own projector window, themes, program list, auto-play and vMix/OBS output. If your
church already uses **BibleShow**, Smart Bible can still drive it instead
(Settings → Output), so your BibleShow look and NDI output keep working unchanged.

- **Works offline.** Reference parsing, word search across 6 public-domain translations
  and meaning-based search all run on the media PC. No internet needed mid-service.
- **Smarter when online.** With an Anthropic API key, Claude also suggests passages for
  vague or misheard queries. Its answers are checked against the Bible text before they're
  shown, and offline results appear immediately either way.
- **Fast.** Typical search takes about 50 ms.

## Install (Windows)

1. Open the repository's **Actions** tab → **Build Windows app** → the latest successful run,
   and download **SmartBible-windows** (or download it from **Releases** once one is published).
2. Unzip it anywhere, e.g. `C:\SmartBible`.
3. Run `SmartBible\SmartBible.exe`. Windows SmartScreen may warn about an unknown publisher.
   Click **More info → Run anyway**.

## First-time setup

1. Connect the projector and set Windows to **Extend** these displays (Win+P).
2. Start Smart Bible. The projector window opens full screen on the second screen.
   With only one screen, press **F11** to open it as a normal window.
3. Pick a look in the **Themes** tab. The monitor above the controls always shows
   exactly what is on the projector.
4. Optional: in **Settings**, choose the projector screen, a stage display, verses per
   slide, the fade time, and data output for vMix/OBS.
5. Optional, for online AI help: paste an Anthropic API key (from console.anthropic.com).
   Without a key everything still works offline.

## The window

**Left: find a passage**

- **Smart search (F2)**: references, quotes, stories, topics (see *How search works*).
- **Word search (F6)**: exact words in the main version, with wildcards:
  `?` one letter (`m?thus?la`), `*` any words (`Paul * Barnabas`), `<abc` words
  starting with abc (`<Mara`), `abc>` words ending with abc (`rim>`). Limit it to the Old or
  New Testament or a range of books; accents are ignored unless you untick it.
- **Browse (F7)**: book → chapter → verse, with the whole chapter to read.

**Right: present it**

- **Monitor** with a LIVE / FROZEN / HIDDEN / PREVIEW badge.
- **Preview** shows the selected passage in the monitor without putting it on screen.
- **Show**, **Freeze** (keep the screen while you find the next verse; unfreeze to show it),
  **Hide**, and **▲ / ▼** for the previous / next verse. Stepping continues past the end of a
  passage into the rest of the chapter, and on into the next chapter.
- **Program**: prepare the service's references in advance, save and load them, and step
  through them with Ctrl+→ / Ctrl+←. BibleShow `.prg` files can be opened too.
- **History**: everything shown this session.
- **Auto-play**: a list of passages or whole chapters that plays verse by verse. Each slide stays
  up for a base time plus a reading time per word, with an optional loop. BibleShow `.vls`
  verse lists can be opened too.
- **Themes**: 10 built-in looks (gradients, paper, white, lower thirds for keying, a stage
  monitor) with an editor for background colour, gradient or your own picture, text areas, fonts,
  colours, outline and shadow. Your themes are saved in `%APPDATA%\SmartBible\themes`.
- **Parallel ▾**: show up to 4 versions on screen at once (stacked, or side by side in the theme).

## Keys

| Key | Action |
|---|---|
| type | results update as you type |
| ↑ / ↓ | move through results |
| **Enter** | put the selected passage on screen |
| Shift+Enter | load it into the monitor without showing it |
| Ctrl+↓ / Ctrl+↑ | next / previous verse |
| F8 | hide |
| F9 | freeze / unfreeze |
| F10 | show the selected passage |
| F11 | open / close the projector window |
| Ctrl+P | add the selected passage to the program |
| Ctrl+→ / Ctrl+← | next / previous program item |
| Ctrl+Shift+S | save the slide as a PNG |
| Esc | clear the search box |
| F2 / Ctrl+L, F6, F7 | smart search, word search, browse |

**System-wide hotkeys**, which work while another program (PowerPoint, a browser) has focus:
Ctrl+Shift+F10 show, Ctrl+Shift+F8 hide, Ctrl+Shift+F9 freeze, Ctrl+Shift+↓/↑ next/previous verse,
Ctrl+Shift+→/← next/previous program item, Ctrl+Shift+Space bring Smart Bible to the front.
They are only active when the output is Smart Bible's own window (BibleShow uses the same keys),
and can be turned off in Settings.

## Output for vMix and OBS

Turn on **Settings → Data output**. On every change Smart Bible writes to the chosen folder:

- `data.xml`: reference, version, label and text (and `Version2`/`Text2`… for parallel versions).
  vMix can use it as an XML data source for a title.
- `reference.txt` and `text.txt`: for an OBS text source set to *Read from file*.
- `image.png`: the slide at 1920×1080. With a transparent theme such as **Lower Third**, the
  picture is transparent outside the band, ready to overlay.

## Using BibleShow instead

Choose **Settings → Output → Send to BibleShow**. Enter then types the reference into BibleShow,
and Hide / next / previous send BibleShow's own hotkeys. Click **Test BibleShow with John 3:16**.
If BibleShow doesn't show the verse, change **Reference format typed into BibleShow** (e.g. to
`jn3.16`) and test again.

## Translations

Bundled (public domain): **KJV, BSB** (Berean Standard Bible, close to NIV wording),
**NHEB** (New Heart English Bible, World English Bible family), **ASV, BBE, YLT**.
All of them are searched at once, so modern and KJV wording both work.

With Smart Bible's own display, the slide shows the main version picked next to the search box
(plus any parallel versions). When driving BibleShow, **what appears on screen comes from
BibleShow** in whatever translation you've selected there (NIV, NKJV, AMP, …).

To search and preview with a licensed translation too, put a copy you're permitted to use
in `%APPDATA%\SmartBible\bibles\` and restart. Supported formats:

- CSV: `book,chapter,verse,text` (book as name or number 1-66)
- Zefania XML
- JSON: `{"id": "NIV", "name": "...", "verses": [[book, chapter, verse, "text"], ...]}`

## How search works

1. **Reference parser.** Handles typed and spoken forms: `jn3.16`, `john chapter 3 verse 16`,
   `first corinthians thirteen four`, `psalm one hundred and nineteen`.
2. **Well-known passages** (`data/famous.json`). About 300 well-known passages with their nicknames
   and famous lines ("the armour of God", "the great commission"), with typo tolerance ("prodical son").
3. **Word search.** BM25 over all translations together, with old-English-aware stemming
   (loveth/loved/loving), spelling correction, and completion of the word you're still typing.
4. **Meaning search.** A small embedding model (bge-small, ONNX, CPU-only) over every BSB verse.
5. **AI (optional, online).** Claude suggests references for fuzzy queries. Unknown books or
   chapters are dropped before display.

On the test set (`tests/eval_queries.py`, 70 operator-style queries) the right passage is in
the top 5 every time, and first 97% of the time, without internet.

## Building from source

```bash
python -m venv .venv && .venv\Scripts\activate
pip install -r requirements-dev.txt
python scripts/build_index.py      # downloads the model, embeds all verses (~10 min, once)
python smartbible_app.py           # run
python -m pytest tests             # tests
python scripts/eval_search.py      # search-quality report
pyinstaller --noconfirm smartbible.spec   # dist\SmartBible\SmartBible.exe
```

`scripts/fetch_bibles.py` re-downloads the public-domain texts into `data/bibles/`.
