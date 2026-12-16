# AGENTS.md

This file provides guidelines for AI agents working on the rembg-imgui repository.

## Project Overview

A lightweight GUI application for background removal using `rembg` and Dear PyGui (ImGui).

## Development Setup

- Python 3.10+
- Virtual environment in `venv/`
- Dependencies in `requirements.txt`

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Running the Application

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

## CI/CD

- `nightly.yml`: GitHub Actions workflow for nightly builds on Windows, macOS, Linux.
- Husky pre-commit hook runs `gh release create` for versioned releases.

## Code Style

- Follow PEP 8.
- Type hints encouraged.
- Keep the GUI responsive: background tasks in threads.

## Adding Features

1. Create a branch.
2. Implement changes.
3. Update `VERSION` file.
4. Commit and push (pre-commit hook will create GitHub release).