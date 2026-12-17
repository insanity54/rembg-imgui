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
- `release.yml`: creates the semver GitHub release on every push to `main`.
- Husky pre-commit hook bumps the patch semver in `VERSION`, `main.py`, and `package.json` automatically.

## Code Style

- Follow PEP 8.
- Type hints encouraged.
- Keep the GUI responsive: background tasks in threads.

## Adding Features

1. Create a branch.
2. Implement changes.
3. Commit (the pre-commit hook bumps the semver automatically).
4. Push to `main` (the release workflow creates the GitHub release).