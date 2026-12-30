# rembg-imgui

A lightweight GUI application for background removal using Dear PyGui (ImGui) and the `rembg` Python module.

![rembg-imgui screenshot](docs/screenshot2.png)

## Features

- Drag & drop images to remove their background (PNG, JPG, JPEG, WebP, BMP, AVIF)
- Automatic background removal on image load
- Batch queue: add multiple images; processed one after another
- Progress bar during processing (indeterminate spinning bar)
- Per-image Save As buttons
- Optional auto-save next to the input image as `<name>_nobg.png`
- Portable executables via PyInstaller (Windows, macOS, Linux)

## Installation

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Running

```bash
python main.py
```

## Building Executables

Use PyInstaller to create portable executables:

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --icon=logo.ico --copy-metadata pymatting --add-data "logo.png:." --add-data "border-white.png:." main.py
```

Output in `dist/`.

## Requirements

- Python 3.10+
- `rembg[cpu]`
- `dearpygui`
- `Pillow`
- `pillow-avif-plugin`

## Development

See [AGENTS.md](AGENTS.md) for developer guidelines.