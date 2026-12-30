#!/usr/bin/env python3
"""rembg-imgui: A lightweight GUI for background removal using Dear PyGui and rembg."""

import ctypes
import os
import queue
import subprocess
import sys
import tempfile
import threading
from collections import deque
from pathlib import Path

import dearpygui.dearpygui as dpg
import numpy as np
from PIL import Image
import rembg

try:
    import pillow_avif  # noqa: F401  (registers the AVIF plugin with Pillow)
except ImportError:
    pass

VERSION = "0.1.11"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".avif")
PREVIEW_MAX_SIZE = 100
QUEUE_THUMB_SIZE = 64

# Drop area border layout (border-white.png is 720x160 with an 8px stroke)
DROP_GROUP_WIDTH = 780
BORDER_WIDTH = 720
BORDER_HEIGHT = 160
BORDER_X = (DROP_GROUP_WIDTH - BORDER_WIDTH) // 2
DROP_MARGIN = 32  # 2em at the default font scale (16px * 2)
DROP_CONTENT_X = BORDER_X + 8 + DROP_MARGIN
DROP_CONTENT_Y = 8 + DROP_MARGIN


def preview_size(width, height, max_size=PREVIEW_MAX_SIZE):
    """Return (w, h) scaled to fit within max_size while keeping aspect ratio."""
    if width <= 0 or height <= 0:
        return max_size, max_size
    scale = min(max_size / width, max_size / height)
    return max(1, int(round(width * scale))), max(1, int(round(height * scale)))


def pil_to_dpg_bytes(pil_img):
    """Convert PIL Image to normalized float32 RGBA data for Dear PyGui.

    Dear PyGui 2.x expects texture data as floats in the 0.0-1.0 range.
    Passing raw 0-255 bytes makes every pixel clamp to white.
    """
    if pil_img.mode != "RGBA":
        pil_img = pil_img.convert("RGBA")
    arr = np.asarray(pil_img, dtype=np.float32) / 255.0
    return arr.flatten()


# ── Cross-thread queues (drained on main thread each frame) ───────
drop_queue = queue.Queue()
result_queue = queue.Queue()

# ── Global state ──────────────────────────────────────────────────
state = {
    "queue": deque(),
    "current_path": None,
    "input_image": None,
    "input_image_path": None,
    "output_image": None,
    "processing": False,
    "input_texture_tag": None,
    "input_img_tag": None,
    "output_texture_tag": None,
    "output_img_tag": None,
}

_tag_counter = 0


def unique_tag(prefix):
    """Return a fresh DPG tag. Reusing deleted aliases in the same frame
    raises 'Alias already exists' in Dear PyGui, so previews use new tags."""
    global _tag_counter
    _tag_counter += 1
    return f"{prefix}_{_tag_counter}"


def delete_tagged(key):
    """Delete a DPG item referenced by state[key] and clear the state slot."""
    tag = state.get(key)
    if tag and dpg.does_item_exist(tag):
        dpg.delete_item(tag)
    state[key] = None


# ── OS file drag & drop via GLFW's native drop callback ───────────
# Dear PyGui's item drop_callback only works for internal widget
# payloads. Native files dragged from the desktop are delivered by
# GLFW (statically linked into Dear PyGui and its symbols exported),
# so we hook glfwSetDropCallback directly via ctypes.
DROPCALLBACK = ctypes.CFUNCTYPE(
    None, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_char_p)
)
_glfw_drop_callback_ref = None


def _glfw_drop_handler(window, count, paths):
    try:
        dropped = []
        for i in range(count):
            raw = paths[i]
            if raw:
                dropped.append(raw.decode("utf-8", errors="surrogateescape"))
        if dropped:
            drop_queue.put(dropped)
    except Exception as exc:
        print(f"Drop handler error: {exc}", flush=True)


def install_glfw_drop_handler():
    """Register our callback with GLFW so OS file drops work."""
    global _glfw_drop_callback_ref
    try:
        from dearpygui import _dearpygui

        lib = ctypes.CDLL(_dearpygui.__file__)
        lib.glfwGetCurrentContext.restype = ctypes.c_void_p
        lib.glfwSetDropCallback.argtypes = [ctypes.c_void_p, DROPCALLBACK]
        lib.glfwSetDropCallback.restype = ctypes.c_void_p

        window = lib.glfwGetCurrentContext()
        if not window:
            print("Drag & drop: no active GLFW window found", flush=True)
            return False

        _glfw_drop_callback_ref = DROPCALLBACK(_glfw_drop_handler)
        lib.glfwSetDropCallback(window, _glfw_drop_callback_ref)
        print("OS file drag & drop handler installed", flush=True)
        return True
    except Exception as exc:
        print(f"Drag & drop setup failed: {exc}", flush=True)
        return False


# ── Preview rendering ────────────────────────────────────────────
def set_input_preview(pil_img):
    raw_bytes = pil_to_dpg_bytes(pil_img)
    w, h = pil_img.size

    delete_tagged("input_img_tag")
    delete_tagged("input_texture_tag")

    tex_tag = unique_tag("##input_texture")
    img_tag = unique_tag("##input_img")
    dpg.add_static_texture(w, h, raw_bytes, tag=tex_tag,
                           parent="##texture_registry")
    pw, ph = preview_size(w, h)
    dpg.add_image(tex_tag, label="Input", tag=img_tag,
                  parent="##input_area", width=pw, height=ph)
    state["input_texture_tag"] = tex_tag
    state["input_img_tag"] = img_tag


def set_output_preview(pil_img):
    raw_bytes = pil_to_dpg_bytes(pil_img)
    w, h = pil_img.size

    delete_tagged("output_img_tag")
    delete_tagged("output_texture_tag")

    tex_tag = unique_tag("##output_texture")
    img_tag = unique_tag("##output_img")
    dpg.add_static_texture(w, h, raw_bytes, tag=tex_tag,
                           parent="##texture_registry")
    pw, ph = preview_size(w, h)
    dpg.add_image(tex_tag, label="Output", tag=img_tag,
                  parent="##output_area", width=pw, height=ph)
    state["output_texture_tag"] = tex_tag
    state["output_img_tag"] = img_tag


def unique_output_path(out_dir, input_path):
    """Build an output filename derived from the input filename."""
    stem = Path(input_path).stem or "image"
    candidate = out_dir / f"{stem}_nobg.png"
    n = 1
    while candidate.exists():
        candidate = out_dir / f"{stem}_nobg_{n}.png"
        n += 1
    return candidate


def add_result_row(input_path, saved_output_path, output_img):
    """Add a completed result row with thumbnail and its own Save As button."""
    thumb = output_img.copy()
    thumb.thumbnail((48, 48))
    tw, th = thumb.size
    raw_bytes = pil_to_dpg_bytes(thumb)

    tex_tag = unique_tag("##result_texture")
    row_tag = unique_tag("##result_row")
    thumb_tag = unique_tag("##result_thumb")
    btn_tag = unique_tag("##result_save_btn")

    dpg.add_static_texture(tw, th, raw_bytes, tag=tex_tag,
                           parent="##texture_registry")
    input_dir = str(Path(input_path).expanduser().resolve().parent)
    with dpg.group(tag=row_tag, parent="##results_area", horizontal=True):
        dpg.add_image(tex_tag, tag=thumb_tag, width=tw, height=th)
        dpg.add_text(Path(input_path).name)
        dpg.add_button(
            label="Save As...", tag=btn_tag, callback=save_output,
            user_data={"source": str(saved_output_path),
                       "initial_dir": input_dir},
        )


# ── Image queue ──────────────────────────────────────────────────
def update_progress_text():
    if not dpg.does_item_exist("progress_text"):
        return
    current = state.get("current_path")
    if not current:
        return
    dpg.set_value("progress_text", f"Processing {Path(current).name}...")


def add_queue_thumbnail(path):
    """Create a thumbnail widget for a queued image.

    Returns a queue entry dict, or None if the image cannot be opened.
    """
    try:
        with Image.open(path) as im:
            thumb = im.copy()
        thumb.thumbnail((QUEUE_THUMB_SIZE, QUEUE_THUMB_SIZE))
    except Exception as exc:
        print(f"Failed to open {path}: {exc}", flush=True)
        return None

    tw, th = thumb.size
    raw_bytes = pil_to_dpg_bytes(thumb)
    tex_tag = unique_tag("##queue_texture")
    img_tag = unique_tag("##queue_img")

    dpg.add_static_texture(tw, th, raw_bytes, tag=tex_tag,
                           parent="##texture_registry")
    dpg.add_image(tex_tag, tag=img_tag, parent="##queue_area",
                  width=tw, height=th)
    return {"path": path, "tex_tag": tex_tag, "img_tag": img_tag}


def remove_queue_thumbnail(entry):
    """Remove a queue entry's thumbnail widgets."""
    if not entry:
        return
    img_tag = entry.get("img_tag")
    if img_tag and dpg.does_item_exist(img_tag):
        dpg.delete_item(img_tag)
    tex_tag = entry.get("tex_tag")
    if tex_tag and dpg.does_item_exist(tex_tag):
        dpg.delete_item(tex_tag)


def enqueue_images(paths):
    """Add one or more image files to the processing queue."""
    added = 0
    for path in paths:
        path = str(path)
        if not os.path.exists(path):
            print(f"File not found: {path}", flush=True)
            continue
        if not path.lower().endswith(IMAGE_EXTENSIONS):
            print(f"Unsupported file type: {path}", flush=True)
            continue
        entry = add_queue_thumbnail(path)
        if entry is None:
            continue
        state["queue"].append(entry)
        added += 1

    if not added:
        print("No supported image files added", flush=True)
        return

    print(f"Queued {added} image(s); {len(state['queue'])} pending", flush=True)

    if state["processing"]:
        update_progress_text()
    else:
        process_next_in_queue()


def load_image_from_path(filepath):
    """Backwards-compatible helper to queue a single image."""
    enqueue_images([filepath])


def process_dropped_files(paths):
    """Handle files dropped from the OS file manager."""
    enqueue_images(paths)


def process_next_in_queue():
    """Start processing the next queued image, if any."""
    global state

    if state["processing"]:
        return

    while state["queue"]:
        entry = state["queue"].popleft()
        remove_queue_thumbnail(entry)
        filepath = entry["path"]
        try:
            pil_img = Image.open(filepath)
        except Exception as exc:
            print(f"Failed to open {filepath}: {exc}", flush=True)
            continue

        state["input_image"] = pil_img
        state["input_image_path"] = filepath
        state["current_path"] = filepath
        state["processing"] = True

        set_input_preview(pil_img)

        if dpg.does_item_exist("##progress_area"):
            dpg.configure_item("##progress_area", show=True)
        update_progress_text()

        remaining = len(state["queue"])
        suffix = f" ({remaining} queued)" if remaining else ""
        print(f"Processing: {filepath}{suffix}", flush=True)

        threading.Thread(
            target=remove_background, args=(filepath,), daemon=True
        ).start()
        return

    # Nothing left to do
    state["processing"] = False
    state["current_path"] = None
    if dpg.does_item_exist("##progress_area"):
        dpg.configure_item("##progress_area", show=False)


# ── Native file dialogs ──────────────────────────────────────────
# On Linux, Tk's built-in file dialog looks out of place (and behaves
# inconsistently in frozen builds). Use the system GTK file chooser via
# the system Python (which has PyGObject installed) instead.
GTK_DIALOG_SCRIPT = r'''
import os
import sys

try:
    import gi
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk
except Exception as exc:
    sys.stderr.write(f"gi unavailable: {exc}\n")
    sys.exit(2)

mode = sys.argv[1]
title = sys.argv[2]
initial_name = sys.argv[3] if len(sys.argv) > 3 else ""
initial_dir = sys.argv[4] if len(sys.argv) > 4 else ""

action = Gtk.FileChooserAction.OPEN if mode == "open" else Gtk.FileChooserAction.SAVE
buttons = (
    "_Cancel", Gtk.ResponseType.CANCEL,
    "_Open" if mode == "open" else "_Save", Gtk.ResponseType.ACCEPT,
)
dlg = Gtk.FileChooserDialog(title=title, transient_for=None, action=action)
dlg.add_buttons(*buttons)
dlg.set_modal(True)
dlg.set_keep_above(True)

if initial_dir and os.path.isdir(initial_dir):
    dlg.set_current_folder(initial_dir)

if mode == "open":
    dlg.set_select_multiple(True)
else:
    dlg.set_do_overwrite_confirmation(True)
    if initial_name:
        dlg.set_current_name(initial_name)

image_filter = Gtk.FileFilter()
image_filter.set_name("Image files")
for pat in ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp", "*.avif"):
    image_filter.add_pattern(pat)
dlg.add_filter(image_filter)

all_filter = Gtk.FileFilter()
all_filter.set_name("All files")
all_filter.add_pattern("*")
dlg.add_filter(all_filter)

resp = dlg.run()
if resp == Gtk.ResponseType.ACCEPT:
    if mode == "open":
        for path in dlg.get_filenames() or []:
            print(path)
    else:
        print(dlg.get_filename() or "")
dlg.destroy()
'''


def _run_native_gtk_dialog(mode, title, initial_name="", initial_dir=""):
    """Run GTK file chooser in the system Python.

    Returns list of paths for "open" (empty on cancel), path string for
    "save" (empty on cancel), or None if GTK/system Python is unavailable.
    """
    if not sys.platform.startswith("linux"):
        return None
    system_python = "/usr/bin/python3"
    if not os.path.exists(system_python):
        return None
    try:
        result = subprocess.run(
            [system_python, "-c", GTK_DIALOG_SCRIPT, mode, title,
             initial_name, initial_dir],
            capture_output=True,
            text=True,
            timeout=600,
        )
    except Exception as exc:
        print(f"Native file dialog failed: {exc}", flush=True)
        return None
    if result.returncode == 2:
        # PyGObject/GTK unavailable in system Python
        return None
    if result.returncode != 0:
        print(f"Native file dialog error: {result.stderr.strip()}",
              flush=True)
        return None
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    if mode == "open":
        return lines
    return lines[0] if lines else ""


def open_image_dialog(title="Select image(s)"):
    paths = _run_native_gtk_dialog("open", title)
    if paths is not None:
        return paths
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        files = filedialog.askopenfilenames(
            title=title,
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.webp *.bmp *.avif")],
        )
        root.destroy()
        return list(files) if files else []
    except Exception as exc:
        print(f"Browse error: {exc}", flush=True)
        return []


def save_image_dialog(title="Save image", initial_name="image.png",
                      initial_dir=""):
    path = _run_native_gtk_dialog("save", title, initial_name, initial_dir)
    if path is not None:
        return path
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        kwargs = {
            "title": title,
            "initialfile": initial_name,
            "defaultextension": ".png",
            "filetypes": [("PNG Image", "*.png"), ("JPEG Image", "*.jpg"),
                          ("AVIF Image", "*.avif")],
        }
        if initial_dir and os.path.isdir(initial_dir):
            kwargs["initialdir"] = initial_dir
        filepath = filedialog.asksaveasfilename(**kwargs)
        root.destroy()
        return filepath or ""
    except Exception as exc:
        print(f"Save dialog error: {exc}", flush=True)
        return ""


# ── Browse images callback ───────────────────────────────────────
def browse_image(sender, data):
    try:
        filepaths = open_image_dialog("Select image(s)")
        if filepaths:
            enqueue_images(filepaths)
    except Exception as exc:
        print(f"Browse error: {exc}", flush=True)


# ── Background removal (runs in worker thread) ───────────────────
def remove_background(input_path):
    """Remove background using rembg; result is delivered via result_queue."""
    try:
        with open(input_path, "rb") as f:
            input_data = f.read()

        output_data = rembg.remove(input_data)

        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp.write(output_data)
            temp_output_path = tmp.name

        result_queue.put((input_path, True, temp_output_path, None))
    except Exception as exc:
        result_queue.put((input_path, False, None, str(exc)))


# ── Processing completion (main thread) ──────────────────────────
def on_processing_complete(input_path, success, output_path=None, error=None):
    global state

    state["processing"] = False

    if dpg.does_item_exist("##progress_area"):
        dpg.configure_item("##progress_area", show=False)

    if success and output_path:
        try:
            output_img = Image.open(output_path)
            state["output_image"] = output_img
            set_output_preview(output_img)

            autosave_next = (
                dpg.does_item_exist("autosave_checkbox")
                and bool(dpg.get_value("autosave_checkbox"))
            )
            if autosave_next:
                out_dir = Path(input_path).expanduser().resolve().parent
            else:
                out_dir = Path.home() / "rembg-imgui-outputs"
                out_dir.mkdir(parents=True, exist_ok=True)
            final_path = unique_output_path(out_dir, input_path)
            output_img.save(final_path)
            print(f"Saved output to: {final_path}", flush=True)

            add_result_row(input_path, final_path, output_img)

            try:
                os.unlink(output_path)
            except OSError:
                pass

        except Exception as exc:
            print(f"Error loading output image: {exc}", flush=True)
            state["output_image"] = None

    elif error:
        print(f"Error during processing {input_path}: {error}", flush=True)

    # Continue with the next queued image
    process_next_in_queue()


# ── Save output via dialog ───────────────────────────────────────
def save_output(sender=None, app_data=None, user_data=None):
    if isinstance(user_data, dict):
        source_path = user_data.get("source")
        initial_dir = user_data.get("initial_dir", "")
    else:
        source_path = user_data
        initial_dir = ""

    if not source_path or not os.path.exists(str(source_path)):
        print(f"Save error: missing output file: {source_path}", flush=True)
        return

    try:
        filepath = save_image_dialog(
            "Save image", Path(source_path).name, initial_dir
        )
        if not filepath:
            return
        if not os.path.splitext(filepath)[1]:
            filepath += ".png"
        img = Image.open(source_path)
        ext = os.path.splitext(filepath)[1].lower()
        if ext in (".jpg", ".jpeg") and img.mode in ("RGBA", "LA"):
            img = img.convert("RGB")
        img.save(filepath)
        print(f"Saved to: {filepath}", flush=True)
    except Exception as exc:
        print(f"Save error: {exc}", flush=True)


# ── Queue draining (main thread) ─────────────────────────────────
def drain_queues():
    while True:
        try:
            paths = drop_queue.get_nowait()
        except queue.Empty:
            break
        process_dropped_files(paths)

    while True:
        try:
            input_path, success, output_path, error = result_queue.get_nowait()
        except queue.Empty:
            break
        on_processing_complete(input_path, success, output_path, error)


# ── Main UI ──────────────────────────────────────────────────────
def main():
    dpg.create_context()
    dpg.create_viewport(title=f"rembg-imgui {VERSION}", width=800, height=760)
    dpg.set_global_font_scale(1.2)

    # Set window icon from logo.png (renders on Linux/macOS/Windows)
    logo_png_path = os.path.join(BASE_DIR, "logo.png")
    if os.path.exists(logo_png_path):
        dpg.set_viewport_small_icon(logo_png_path)
        dpg.set_viewport_large_icon(logo_png_path)

    with dpg.texture_registry(tag="##texture_registry"):
        pass

    with dpg.window(label="rembg-imgui", tag="##main_window", width=800, height=760,
                    no_title_bar=True, no_close=True, no_collapse=True):
        # Drop target area
        with dpg.group(tag="##drop_area"):
            # Reserve layout space without giving the group explicit
            # width/height (which makes Dear PyGui stretch child buttons).
            dpg.add_spacer(width=DROP_GROUP_WIDTH, height=BORDER_HEIGHT)
            border_png_path = os.path.join(BASE_DIR, "border-white.png")
            if os.path.exists(border_png_path):
                from PIL import Image as PILImage
                with PILImage.open(border_png_path) as border_img:
                    bw, bh = border_img.size
                    border_raw = pil_to_dpg_bytes(border_img)
                dpg.add_static_texture(bw, bh, border_raw, tag="##border_bg",
                                       parent="##texture_registry")
                dpg.add_image("##border_bg", tag="##border_bg_widget",
                              parent="##drop_area", width=bw, height=bh,
                              pos=(BORDER_X, 0))
            else:
                dpg.add_text("(border image missing)")

            # Position the content as a group (setting pos directly on a
            # button makes Dear PyGui stretch it to the full container width).
            with dpg.group(tag="##drop_content",
                           pos=(DROP_CONTENT_X, DROP_CONTENT_Y)):
                dpg.add_text("Drag & drop image(s) here to remove their backgrounds",
                             color=(200, 200, 200, 255))
                dpg.add_text("Supported: PNG, JPG, JPEG, WebP, BMP, AVIF",
                             color=(150, 150, 150, 255))
                dpg.add_button(label="Browse Image(s)", tag="browse_btn",
                               callback=browse_image, width=150)

        # Settings
        with dpg.group(tag="##settings"):
            dpg.add_checkbox(
                label="Auto-save next to input image (*_nobg.png)",
                tag="autosave_checkbox",
                default_value=False,
            )

        # Previews: input on the left, output on the right
        with dpg.group(tag="##image_area", horizontal=True):
            with dpg.group(tag="##input_area"):
                pass
            with dpg.group(tag="##output_area"):
                pass

        # Progress area (shown during processing)
        with dpg.group(tag="##progress_area", show=False):
            dpg.add_text("Processing...", tag="progress_text")
            dpg.add_progress_bar(tag="progress_bar", width=300, default_value=-1.0)

        # Thumbnails of images waiting in the queue
        with dpg.group(tag="##queue_section"):
            dpg.add_text("Queue:", color=(180, 180, 180, 255))
            with dpg.child_window(tag="##queue_scroll", width=760, height=84,
                                  horizontal_scrollbar=True, border=False):
                with dpg.group(tag="##queue_area", horizontal=True):
                    pass

        # Completed results, each with its own Save As button.
        # No inner scroll area: the main window scrolls when the list grows.
        with dpg.group(tag="##results_section"):
            dpg.add_text("Completed:", color=(180, 180, 180, 255))
            with dpg.group(tag="##results_area"):
                pass

    dpg.setup_dearpygui()
    dpg.show_viewport()

    # Hook native OS drag & drop after the GLFW window/context exists
    install_glfw_drop_handler()

    while dpg.is_dearpygui_running():
        dpg.render_dearpygui_frame()
        drain_queues()

    dpg.destroy_context()


if __name__ == "__main__":
    main()
