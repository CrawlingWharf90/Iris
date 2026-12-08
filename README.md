# Iris

Iris generates YouTube thumbnails from a short **prompt** (what the video is about) and a **theme** (e.g. `finance`):
by default 5 regular video thumbnails (1280×720) and 5 Shorts covers (1080×1920). Counts (1–10 each),
resolutions and the image style are configurable. It uses FLUX or Qwen-Image locally,
and it can read a YouTube link (videos up to 10 h) and write the prompt and theme for you.

It has three front ends that share the same saved prompt, theme and settings:

* **GUI**: a neumorphic PySide6 window (`iris -s`)
* **TUI**: a menu in the terminal (`iris -t`)
* **CLI**: one-shot commands (`iris -r`, `iris -ar <link>`, …)

Every run produces a **zip** with `video/` and `shorts/` folders plus an `iris.json` file listing the prompts and seeds used.

---

## Install

Requires Python 3.10 or newer.

**Windows:** download `Iris-Setup-<version>.exe` from the
[releases page](https://github.com/CrawlingWharf90/Iris/releases) and run it. It installs for your user (no admin
rights) into `%LOCALAPPDATA%\Programs\Iris` and adds the `iris` command to PATH.

**macOS / Linux:**
```bash
curl -fsSL https://raw.githubusercontent.com/CrawlingWharf90/Iris/main/unix_installer.sh | bash
# or, from a clone / extracted release:  ./unix_installer.sh
```
It installs into `~/.local/share/iris` (change it with `--dir`) and adds a marked PATH line to your shell start-up files.

Then open a **new** terminal:

```
iris --launch     # goes to the Iris folder and activates its environment (creates it the first time)
iris -init        # installs Iris, PyTorch (CUDA 12.8 build with an NVIDIA GPU) and the AI libraries,
                  # then offers the optional modules
```

`iris --launch` changes the current window in Windows **cmd**. From PowerShell, and on macOS/Linux, it opens a shell
inside the current window instead (a program can't change the folder of the shell that started it); type `exit` to leave.
You don't need to launch Iris to use it: `iris -s`, `iris -r ...` and the other commands work from any folder.

| command | what it does |
|---|---|
| `iris --launch` | open the Iris folder with its environment active |
| `iris -init` | set up the environment (pip install, PyTorch, AI libraries, optional modules) |
| `iris -om`, `--opt-mods` | pick optional modules: type the numbers (`1`, `12`, `1,2`, `1 2`), `0` for none |
| `iris --update` | check the GitHub releases; with several newer versions you pick one, `iris --update latest` takes the newest. `--pre` includes pre-releases |
| `iris --uninstall` | remove Iris completely: files, environment, settings, the AI models it downloaded, temporary files and the PATH entry. `--keep-models` keeps the models, `-y` skips the questions |

Optional modules: **Dictation & audio transcription** (the microphone buttons; transcribing videos without captions)
and **No-text check** (see **No text in images**).

`FLUX.2 [klein]` needs a recent diffusers. If you get *"cannot load … Flux2KleinPipeline"*, run
`pip install -U git+https://github.com/huggingface/diffusers` inside the environment.

## Image models

| backend (`-set general backend …`) | model | notes |
|---|---|---|
| `flux2-klein` *(default)* | black-forest-labs/FLUX.2-klein-4B | 4 steps, ~13 GB VRAM, Apache 2.0 |
| `flux1-schnell` | black-forest-labs/FLUX.1-schnell | 4 steps, 12B: use `offload model` below 24 GB |
| `qwen-image` | Qwen/Qwen-Image | 50 steps, best text rendering, 20B (heavy) |
| `diffusers` | any repo set with `-set general model_id <repo>` | generic text-to-image |
| `mock` | – | placeholder images for testing |

`-set model_id Qwen/Qwen-Image-2512` swaps in another repo for the same backend.
`-set offload sequential` uses the least VRAM (and is the slowest).
Each thumbnail uses a different composition idea (close-up, split, hero shot, flat lay, …).

### Text in images

| setting | what it does |
|---|---|
| `allow_text` (Text in thumbnails) | **on**: asks for bold headline lettering. **off** (default): asks for no text, which models often ignore |
| `no_text` (No text in images) | **guarantees** no text: every image is checked with OCR. If text is found it is regenerated with a new seed (up to 2 times, progress and ETA adjust), and any text still left is painted out. Needs the *No-text check* optional module (`iris -om`); without it, only the prompt asks |

The two settings exclude each other: turning one on turns the other off. Each thumbnail's result
(`clean`, `clean after 1 retry`, `text painted out`) is recorded in the zip's `iris.json`.

### Images: style, resolution, count

| setting | default | values |
|---|---|---|
| `style` | `auto` (Let Model Decide: each thumbnail gets a different look) | Photorealistic (Realism), Cinematic, Anime, Sci-Fi & Cyberpunk, Digital Painting & Concept Art, Fantasy Art, Western Cartoon & Comic Style, CGI & 3D Rendered, Pixel Art & Retro Game, Traditional & Classical Art, Surreal, Abstract & Experimental, or Other (your own words) |
| `video_resolution` | `1280x720` | presets `1280x720`, `1920x1080`, `2560x1440`, `3840x2160`, `854x480`, or any `WxH` (256–4096) |
| `shorts_resolution` | `1080x1920` | presets `1080x1920`, `720x1280`, `1440x2560`, `2160x3840`, or any `WxH` |
| `video_count` / `shorts_count` | `5` / `5` | 1–10 each (so 1–20 per prompt) |

The model renders at its preferred size in the target's aspect ratio (any ratio works, e.g. 1080x1350).
The image is then resized to the exact resolution, so 4K output is upscaled. JPEGs are re-encoded at lower quality when
needed to stay under YouTube's 2 MB thumbnail limit.

## Auto mode (YouTube link → prompt + theme)

1. yt-dlp reads the title, description, tags, chapters and the captions (manual captions first, then auto-captions).
2. If a video has no captions and `faster-whisper` is installed (`pip install faster-whisper`), the audio is transcribed.
3. A local **Qwen3-4B-Instruct-2507** summarises the transcript in chunks (long videos are sampled down to 24 chunks),
   then writes the prompt from **what is said in the video**, then the theme. The title and description are not shown to the model
   when a transcript exists, so it can't just reword the title. If a video has no captions and can't be transcribed,
   a warning says the prompt came from the title/description instead.
   If the selected LLM can't be loaded, auto mode stops with an error instead of quietly falling back to the title.
4. In parallel, **snapshots** are taken from the video (see below). Each stage has its own progress bar with an ETA.

### Video snapshots (starting images)

Iris takes one snapshot at a random moment in every `snapshot_interval` seconds of the video (default 60 s, `0` = off),
up to `max_snapshots` (default 40). For example, a 10-minute video at 60 s gives 10 snapshots.
Frames are grabbed by seeking into the stream with ffmpeg (bundled through `imageio-ffmpeg`), so the video is never downloaded in full.
Black and blank frames are dropped, the sharpest and most colourful frames come first, and near-duplicates go last.
Each thumbnail starts from a different snapshot (cycling when there are more thumbnails than snapshots).

| model | how the snapshot is used |
|---|---|
| FLUX.2 [klein] | passed as a reference image |
| FLUX.1 [schnell], Qwen-Image, other diffusers repos | image-to-image with `snapshot_strength` (0.1 = stay close to the frame, 1.0 = ignore it; default 0.7) |

Snapshots are used by the GUI's auto mode, by `iris -ar`, and by the TUI's *Auto from link* → *Generate images*
while the prompt and theme stay unchanged. They are temporary files, deleted when Iris closes.

You can also run the language model through Ollama: `iris -set auto llm ollama` (model: `-set auto ollama_model qwen3:4b`).
With `-set auto llm none`, the prompt and theme come from the video's title, description and tags only.

---

## CLI

| command | what it does |
|---|---|
| `iris -s`, `--start` | start the GUI |
| `iris -t`, `--tui` | start the TUI |
| `iris -p [TEXT\|FILE]`, `--prompt` | set the prompt. With no value it uses the default (`prompt.path`, then `prompt.default`) |
| `iris -n [TEXT\|FILE]`, `--theme` | set the theme, with the same defaults as `-p` |
| `iris -a LINK`, `--auto` | build the prompt and theme from a video, print them and store them |
| `iris -r [PROMPT] [THEME]`, `--run` | generate thumbnails; the arguments are optional (text or .txt) and default to the stored values |
| `iris -e prompt\|theme [VALUE]`, `--edit` | edit the stored value; with no VALUE an edit window opens with Confirm / Cancel |
| `iris -set SETTING [VALUE]`, `--settings` | see **Settings from the CLI** below |
| `iris -ar LINK` | auto mode, then generate |
| `iris -ggd` | ask for the prompt, then the theme, then generate |
| `-m default\|video\|shorts` | which thumbnails to make (10 / 5 video / 5 Shorts); default: the saved mode |
| `-o DIR` | folder for the zip for this run (default: `general.output_dir`) |

```powershell
iris -set prompt path C:\notes\prompt.txt   # default file for `iris -p`
iris -p -n finance -r -m video
iris -r "I tried every budgeting app for 30 days" "personal finance"
iris -ar https://www.youtube.com/watch?v=VIDEO_ID -m shorts
```


## Managing models (`iris -mod`)

```powershell
iris -mod                          # every supported model: green = installed, red = missing, yellow = incomplete
iris -mod install flux2-klein      # shows the download size and free disk space, then downloads (with progress + ETA)
iris -mod uninstall qwen-image     # asks, then deletes the weights and tells you how much space was freed
iris -mod uninstall Qwen/Qwen-Image -y    # repo ids work too; -y skips the questions
```

The list covers the image models (`flux2-klein`, `flux1-schnell`, `qwen-image`, and your custom repo if you set one),
the auto-mode `llm`, and the Whisper models (`whisper-tiny` … `whisper-turbo`). ● marks the ones your settings use.
It also shows each model's approximate VRAM need: red means more than your GPU has, and `install` asks before
downloading such a model. Models that were downloaded automatically on first use appear and can be removed too.
Other repos found in the cache are listed at the bottom and can be removed by repo id.
Installing skips files the app never loads (for example FLUX.1 [schnell]'s duplicate single-file checkpoint: ~29 GB instead of ~53 GB).

### Uninstalling: what gets removed

Iris records every AI model it loads, and the model list (`iris -mod`) is part of the code. `iris --uninstall` deletes
all of them from the Hugging Face cache, so models added in future versions are removed too.
Other models in the same cache are left alone. It also removes the settings folder, temporary snapshot/audio folders,
the install folder and the PATH entry (Windows: through the installer's uninstaller, which *Apps & features* also runs).

### Settings from the CLI

```powershell
iris -set                          # list every setting
iris -set general                  # list one section
iris -set video_count 8            # set a value
iris -set video_resolution 1920x1080
iris -set style "macro food photography"      iris -set style auto   (= let model decide)
iris -set appearance dark          # GUI theme
iris -set remember                 # on/off settings: no value = toggle (False -> True -> False)
iris -set remember false           # ...or set it explicitly
iris -set style                    # non on/off setting without a value: shows it and its options
iris -set prompt path C:\notes\prompt.txt  # `path`/`default` exist for prompt and theme, so name the section
```

A setting can be written as `key`, `section key` or `section.key`. Invalid values are rejected with a message.
The on/off settings are `allow_text`, `no_text`, `remember`, `whisper`, `allow_dictation`.
`style` takes one of `auto`, `photorealistic`, `cinematic`, `anime`, `scifi`, `concept`, `fantasy`, `cartoon`, `cgi`, `pixel`,
`classical`, `surreal`, `abstract` (the menu names work too, e.g. `"Sci-Fi & Cyberpunk"`). Any other text becomes a custom style.

The CLI does not preview images. It saves the zip straight to the output folder and prints its path.
Options can be combined. They run in this order: settings, edit, prompt/theme, auto, ggd, run, then TUI/GUI.

## TUI

```
1. Define prompt        weight  0
2. Define theme         weight  0
3. Auto from link       weight  1
4. Generate images      weight -1   (greyed out until a prompt and a theme exist)
5. Settings             weight  0   (mode, model, style, resolutions, counts, remember, theme, ...)
0. Quit                 weight 99
```

You can type several options: `12`, `1,2`, `1 2` and `1-2` all queue view 1, then view 2. The weights decide what actually runs:

* weight ≥ 99 wins over everything and runs alone (`04` → quit);
* among the other non-negative weights only the highest runs, in the order typed (`123` / `132` → only 3);
* negative weights always run, last (`34` → auto, then generate; `124` → prompt, theme, generate).

To add a view, add one `View(...)` line in `iris/tui.py` with its weight.

In text views, **Enter** confirms and moves to the next queued view; **Shift+Enter** cancels and empties the queue.
**Esc** also cancels, for terminals that cannot tell Shift+Enter from Enter (for example some VS Code setups).
`Ctrl+U` clears the field.

## GUI

* **Mode Toggle** at the top switches Manual (prompt + theme) and Auto (YouTube link + editable prompt/theme previews).
  In Auto, **Analyze** fills the previews so you can edit them before generating. **Generate** with an empty or new link runs the analysis first.
* **Both / Video / Shorts** next to Generate picks the generation mode.
* Results: click a thumbnail to select it, **double-click** for a full-screen preview (←/→ browse, Space selects, Esc closes).
  **Download** zips the selected thumbnails, or all of them if none is selected. **Back** returns to the input view. `Ctrl+A` selects all.
* **Dictate** (above the prompt, in both manual and auto mode): click, speak, click **Stop** (auto-stops after 2 min).
  The transcript is inserted at the caret, or added to the end if you weren't typing in the field.
  The buttons only appear when the speech extras are installed. Settings → Dictation then has an **Allow dictation** switch
  (on by default) plus the model and language.
* ◐ switches theme (light / dark). ⚙ opens the settings: theme, style, resolutions (presets or **Custom…** with width/height
  fields), number of video and Shorts thumbnails (sliders, 1–10), model, auto mode, dictation, default .txt files.
  Settings are saved and shared with the CLI and TUI. The settings window closes only with **Save** or **Cancel**,
  and the mouse wheel scrolls it without changing any value.

### Themes

Themes live in `iris/themes.py`. To add one, copy the `dark` entry under a new name and change the colours.
It then appears in the GUI's theme list and works with `iris -set appearance <name>` and the ◐ button.

### Remembering prompts

With **Remember prompts and link** off (the default), the GUI and the TUI start with empty fields and write nothing you
typed or generated (prompt, theme, YouTube link, auto-mode results) to disk. Turn it on (`iris -set remember`) to keep
everything between sessions and share it with the CLI. Turning it off again deletes the stored link and auto-mode results.

The CLI always keeps the prompt and theme it was given, because each command runs separately: `iris -p ...` followed
by `iris -r` relies on it. The GUI and TUI don't load those values while the setting is off.

### Releasing a new version (maintainers)

1. Bump `VERSION` (the single source of the version: the app, `pyproject.toml` and the Windows installer all read it).
2. Commit, then tag and publish a GitHub release named `v<version>`. `iris --update` installs the release's source archive.
3. For new Windows users, build `Iris-Setup-<version>.exe` with Inno Setup 6.3+ (`ISCC iris.iss`, output in `dist\`)
   and attach it to the release.

The GitHub repository is set in `iris/__init__.py` (`__repo__`), `iris.iss` (`AppRepo`) and `unix_installer.sh` (`REPO`).

To try the app without a GPU or any downloads, switch to the placeholder backend:
`iris -set general backend mock`.

## Where things are stored

`%APPDATA%\Iris\settings.json` (settings), `state.json` (current prompt/theme; link and auto prompts only when
remembering) and `runs\` (the last 5 runs' images).
On macOS/Linux this is `~/Library/Application Support/Iris` or `~/.config/iris`. Set `IRIS_CONFIG_DIR` to use another folder.
