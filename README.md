# Smart Bible

Find the verse the preacher means, fast, and put it on screen.

Smart Bible is a complete Bible presentation program for churches. Its window is laid out the
way BibleShow operators know (Reference, Browser, Control, Monitor, Options, Program, Search,
History and AutoPlay panels), and it adds **Smart search**. Type a reference (`jn 3 16`), a quote
from any translation (`love is patient`), a story (`the prodigal son`) or just what the sermon is
about (`God's plans to prosper us`), and Smart Bible finds the passage.

- **Up to 4 displays**: projector, stage monitor, livestream… each as a window on a screen,
  an **NDI** source and/or **data files** for vMix/OBS, with its own versions and theme, or as a
  mirror of another display.
- **Themes**: colour, gradient, moving gradient, picture or looping video backgrounds; picture
  enhancements, blur, vignette, transparency, borders, lower-third bands; full font, outline,
  shadow and glow control; words of Christ in red. Imports BibleShow `.thm` theme settings.
- **19 transition effects**, parallel display of up to 4 versions, long verses split into pages,
  short verses joined, highlighted words, copyright notices.
- **AutoPlay** with a topical verse database, favorites and whole books, timing, transitions,
  random themes, progress lines and playlists.
- **Works offline.** Everything except the optional Claude suggestions runs on the media PC.
- Up to **4 instances** (profiles), standalone or following instance 1.

If your church keeps using **BibleShow**, Smart Bible can drive it instead
(Options → Configure → Display → Output → *Send to BibleShow*).

## Install (Windows)

1. Open the repository's **Actions** tab → **Build Windows app** → the latest successful run,
   and download **SmartBible-windows** (or download it from **Releases** once one is published).
2. Unzip it anywhere, e.g. `C:\SmartBible`.
3. Run `SmartBible\SmartBible.exe`. Windows SmartScreen may warn about an unknown publisher.
   Click **More info → Run anyway**.

For NDI output, install the free NDI Runtime or NDI Tools (ndi.video) on the same PC.

## First-time setup

1. Connect the projector and set Windows to **Extend** these displays (Win+P).
2. Start Smart Bible. Display 1 opens full screen on the last screen. With only one screen,
   press **F11** to open it as a normal window.
3. **Options → Themes**: click a theme. **Configure** changes its background, layout and text;
   the Monitor shows every change as you make it.
4. **Options → Configure → Display**: choose the screen for each display, turn on a stage display
   (Display 2 uses the *Stage Monitor* theme), NDI, or data output.
5. Optional: **Options → Preferences → Smart search**: paste an Anthropic API key
   (console.anthropic.com) for online help with vague queries.

## The panels

The buttons along the top show or hide each panel. Drag a panel's title bar to move it, or drag
it out to float it; the layout is remembered (*Preferences → Reset the panel layout* restores it).

- **Reference**: tick versions (up to 4 in parallel, drag to reorder), pick book, chapter and verse,
  or type a reference (`mt6.9`, `gen 2 18`) and press Enter. Anything that isn't a reference is
  looked up with Smart search. ◀ ▶ change chapter, ▲ ▼ change verse.
- **Browser**: the chapter, with ▶ (show) and + (add to program) beside each verse, and ❄ (freeze)
  and ⊘ (hide) beside the verse on screen. Words of Christ are red. **Select words to highlight
  them on screen.** Books / Chapters / Verses jump around the Bible; the slider sets the text size.
- **Control**: Preview, Show / Freeze / Unfreeze, Hide, ▲ ▼.
- **Monitor**: what display 1-4 shows (click a number), or the preview. The numbers are coloured
  by state: red live, orange frozen, grey hidden or off. *Save as…* saves the slide as a picture.
- **Options**: Themes, Configure (Display, Aspect, Transitions, Copyright, Background, Layout,
  Text), Preferences (skin, night mode, browser, instances, Smart search) and Bibles.
- **Program**: the service plan. Add (F2), reorder, Load (F3) / Save (F4); ▲ ▼ or + / − step
  through it on screen. BibleShow `.prg` files open too.
- **Search**: exact words in the main version with a range (Bible, OT, NT, Gospels, Paul's
  letters, current book…), accent sensitivity, whole words and wildcards:
  `?` one letter (`m?thus?la`), `*` any words (`Paul * Barnabas`), `<Mara` starts with, `rim>`
  ends with. Results open in the Browser.
- **Smart search** (Ctrl+F): references, quotes, stories and topics (see *How search works*).
- **History**: everything shown this session; right-click to add to the program or favorites.
- **AutoPlay**: build a verse list (+ adds the selected passage up to the chosen verse) or load
  one from the **Topical Bible** (37 topics), **Favorites** (★) or **All Books**. Preview plays in
  the Monitor only; Play / Pause, Hide, ▲ ▼. Configure timing (duration plus reading time per word,
  loop, shuffle), transition, theme (or RANDOM) and progress lines. A **playlist** saves the
  verses and the settings, and can start when Smart Bible starts. BibleShow `.vls` lists open too.

### Presenting, as in BibleShow

Choosing a passage *views* it. **Show** (F10) puts it on screen, and **while showing, whatever
you view goes on screen straight away**. **Freeze** (F10 again) keeps the screen as it is while you
look for the next passage; unfreezing (F10) shows your new choice. **Hide** (Esc) clears the
screen. **Enter** switches between show and hide.

## Keys

| Key | Action |
|---|---|
| F1 | help |
| F2 | add the current passage to the Program |
| F3 / F4 | load / save a Program |
| F5 | type a reference |
| F6 | word search |
| F7 | Preview on / off |
| F8 | browse books and versions |
| F9 | view the typed reference |
| F10 | Show / Freeze / Unfreeze |
| F11 | Display 1 as a window (one-screen set-ups) |
| F12 | exit |
| Esc | hide, and stop AutoPlay |
| Enter | switch between show and hide |
| PgDn / PgUp | next / previous verse |
| + / − | next / previous Program item |
| Ctrl+F | Smart search; then ↑ ↓ through results, Enter shows, Shift+Enter previews |
| Ctrl+Shift+S | save the slide as a picture |

**System-wide hotkeys** (while PowerPoint or a browser has focus): Ctrl+Shift+F10 show,
Ctrl+Shift+F8 hide, Ctrl+Shift+F9 freeze, Ctrl+Shift+↓/↑ next/previous verse, Ctrl+Shift++/−
next/previous program item, Ctrl+Shift+Space bring Smart Bible forward. Only instance 1 uses them,
and not while sending to BibleShow (it uses the same keys). Turn them off under
Configure → Display.

Closing with **Ctrl** held down skips saving the settings, to undo experiments.

## Instances

*Preferences → Open another instance* starts instance 2, 3 or 4, each with its own settings,
displays and themes (`SmartBible.exe --profile 2`). Tick **Connected** in an extra instance to make
it follow whatever instance 1 shows. *Desktop shortcut* makes a shortcut to the current instance.

## Output for vMix and OBS

Tick **Data** for a display (Options → Configure → Display). On every change Smart Bible writes
to its folder (default `%APPDATA%\SmartBible\output`, `output-2`… for the other displays):

- `data.xml`: reference, version, label and text (and `Version2`/`Text2`… for parallel versions).
  vMix can use it as an XML data source for a title.
- `reference.txt` and `text.txt`: for an OBS text source set to *Read from file*.
- `image.png`: the slide at 1920×1080. With a transparent theme such as **Lower Third**, the
  picture is transparent outside the band, ready to overlay.

Or tick **NDI** to send the display as an NDI source (with transparency) to vMix, OBS (with the
NDI plugin), or a projection PC running NDI Studio Monitor.

## Using BibleShow instead

Options → Configure → Display → Output → **Send to BibleShow**. Showing then types the reference
into BibleShow, and Hide / next / previous send BibleShow's own hotkeys. Use *BibleShow settings…*
→ **Test with John 3:16**; if BibleShow doesn't show the verse, change the reference format
(e.g. to `jn3.16`) and test again.

## Moving from BibleShow

Smart Bible opens BibleShow's program (`.prg`) and verse list (`.vls`, `.pls`) files and imports
the settings from `.thm` theme files (Options → Themes → Import…; keep the theme's picture or video
in the same folder). BibleShow's Bible modules are encrypted and licensed to BibleShow, so they
can't be used: install your own licensed copies under Options → Bibles.

## Translations

Bundled (public domain): **KJV, BSB** (Berean Standard Bible, close to NIV wording),
**NHEB** (New Heart English Bible, World English Bible family), **ASV, BBE, YLT**.
All of them are searched at once, so modern and KJV wording both work.

With Smart Bible's own displays, the slide shows the versions ticked in the Reference panel
(up to 4 in parallel; displays 2-4 can show their own). When driving BibleShow, **what appears on screen comes from
BibleShow** in whatever translation you've selected there (NIV, NKJV, AMP, …).

To use a licensed translation, install a copy you're permitted to use with
**Options → Bibles → Install from file…** (it is copied to `%APPDATA%\SmartBible\bibles\`).
Bibles can also be renamed (short and full name) there. Supported formats:

- CSV: `book,chapter,verse,text` (book as name or number 1-66)
- Zefania XML (red-letter text is shown as words of Christ)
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
