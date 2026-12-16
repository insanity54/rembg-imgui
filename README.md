# rembg-imgui

A lightweight GUI application for background removal using Dear PyGui (ImGui) and the `rembg` Python module.

## Features

- Drag & drop images to remove their background
- Progress bar during processing (indeterminate spinning bar)
- Save output images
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
pyinstaller --onefile --windowed --icon=icon.ico --add-data "icon.png:." main.py
```

Output in `dist/`.

## Requirements

- Python 3.10+
- `rembg`
- `dearpygui`
- `Pillow`

## Development

See [AGENTS.md](AGENTS.md) for developer guidelines.