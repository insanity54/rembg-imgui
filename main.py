#!/usr/bin/env python3
"""rembg-imgui: A lightweight GUI for background removal using Dear PyGui and rembg."""

import ctypes
import os
import queue
import tempfile
import threading
from pathlib import Path

import dearpygui.dearpygui as dpg
import numpy as np
from PIL import Image
import rembg

try:
    import pillow_avif  # noqa: F401  (registers the AVIF plugin with Pillow)
except ImportError:
    pass

VERSION = "0.1.0"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".avif")
PREVIEW_MAX_SIZE = 100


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


# ── Image loading ────────────────────────────────────────────────
def load_image_from_path(filepath):
    """Load an image file, display it, and immediately remove its background."""
    global state

    if state["processing"]:
        print("Still processing previous image, ignoring new image")
        return

    if not filepath:
        return

    filepath = str(filepath)
    if not os.path.exists(filepath):
        print(f"File not found: {filepath}")
        return
    if not filepath.lower().endswith(IMAGE_EXTENSIONS):
        print(f"Unsupported file type: {filepath}")
        return

    try:
        pil_img = Image.open(filepath)
    except Exception as exc:
        print(f"Failed to open {filepath}: {exc}")
        return

    state["input_image"] = pil_img
    state["input_image_path"] = filepath
    state["output_image"] = None
    state["processing"] = False

    raw_bytes = pil_to_dpg_bytes(pil_img)
    w, h = pil_img.size

    delete_tagged("input_img_tag")
    delete_tagged("input_texture_tag")
    delete_tagged("output_img_tag")
    delete_tagged("output_texture_tag")

    tex_tag = unique_tag("##input_texture")
    img_tag = unique_tag("##input_img")
    dpg.add_static_texture(w, h, raw_bytes, tag=tex_tag,
                           parent="##texture_registry")
    pw, ph = preview_size(w, h)
    dpg.add_image(tex_tag, label="Input", tag=img_tag,
                  parent="##image_area", width=pw, height=ph)
    state["input_texture_tag"] = tex_tag
    state["input_img_tag"] = img_tag

    if dpg.does_item_exist("save_btn"):
        dpg.configure_item("save_btn", enabled=False)

    print(f"Loaded image: {filepath}", flush=True)

    # Automatically remove the background as soon as an image is added
    start_processing()


def process_dropped_files(paths):
    """Handle files dropped from the OS file manager."""
    if state["processing"]:
        return
    for path in paths:
        if path.lower().endswith(IMAGE_EXTENSIONS):
            load_image_from_path(path)
            return
    print(f"Dropped file(s) not supported: {paths}")


# ── Browse image callback ────────────────────────────────────────
def browse_image(sender, data):
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        filepath = filedialog.askopenfilename(
            title="Select image",
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.webp *.bmp *.avif")],
        )
        root.destroy()
        if filepath:
            load_image_from_path(filepath)
    except Exception as exc:
        print(f"Browse error: {exc}")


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

        result_queue.put((True, temp_output_path, None))
    except Exception as exc:
        result_queue.put((False, None, str(exc)))


# ── Processing completion (main thread) ──────────────────────────
def on_processing_complete(success, output_path=None, error=None):
    global state

    state["processing"] = False

    if dpg.does_item_exist("##progress_area"):
        dpg.configure_item("##progress_area", show=False)

    if success and output_path:
        try:
            output_img = Image.open(output_path)
            state["output_image"] = output_img

            raw_bytes = pil_to_dpg_bytes(output_img)
            w, h = output_img.size

            delete_tagged("output_img_tag")
            delete_tagged("output_texture_tag")

            tex_tag = unique_tag("##output_texture")
            img_tag = unique_tag("##output_img")
            dpg.add_static_texture(w, h, raw_bytes, tag=tex_tag,
                                   parent="##texture_registry")
            pw, ph = preview_size(w, h)
            dpg.add_image(tex_tag, label="Output", tag=img_tag,
                          parent="##image_area", width=pw, height=ph)
            state["output_texture_tag"] = tex_tag
            state["output_img_tag"] = img_tag

            if dpg.does_item_exist("save_btn"):
                dpg.configure_item("save_btn", enabled=True)

            out_dir = Path.home() / "rembg-imgui-outputs"
            out_dir.mkdir(exist_ok=True)
            final_path = out_dir / f"output_{Path(output_path).name}"
            output_img.save(final_path)
            print(f"Saved output to: {final_path}", flush=True)

            try:
                os.unlink(output_path)
            except OSError:
                pass

        except Exception as exc:
            print(f"Error loading output image: {exc}")
            state["output_image"] = None

    elif error:
        print(f"Error during processing: {error}")


# ── Start processing ─────────────────────────────────────────────
def start_processing():
    global state

    if state["processing"] or state["input_image"] is None:
        return

    state["processing"] = True

    if dpg.does_item_exist("##progress_area"):
        dpg.configure_item("##progress_area", show=True)
    if dpg.does_item_exist("progress_text"):
        dpg.set_value("progress_text", "Processing...")

    input_path = state.get("input_image_path")
    if input_path:
        threading.Thread(
            target=remove_background, args=(input_path,), daemon=True
        ).start()


# ── Save output via dialog ───────────────────────────────────────
def save_output():
    global state

    if state["output_image"] is None:
        return

    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        filepath = filedialog.asksaveasfilename(
            title="Save image",
            defaultextension=".png",
            filetypes=[("PNG Image", "*.png"), ("JPEG Image", "*.jpg"),
                       ("AVIF Image", "*.avif")],
        )
        root.destroy()
        if filepath:
            state["output_image"].save(filepath)
            print(f"Saved to: {filepath}")
    except Exception as exc:
        print(f"Save error: {exc}")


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
            success, output_path, error = result_queue.get_nowait()
        except queue.Empty:
            break
        on_processing_complete(success, output_path, error)


# ── Main UI ──────────────────────────────────────────────────────
def main():
    dpg.create_context()
    dpg.create_viewport(title=f"rembg-imgui {VERSION}", width=800, height=600)
    dpg.set_global_font_scale(1.2)

    # Set window icon from logo.png (renders on Linux/macOS/Windows)
    logo_png_path = os.path.join(BASE_DIR, "logo.png")
    if os.path.exists(logo_png_path):
        dpg.set_viewport_small_icon(logo_png_path)
        dpg.set_viewport_large_icon(logo_png_path)

    with dpg.texture_registry(tag="##texture_registry"):
        pass

    with dpg.window(label="rembg-imgui", tag="##main_window", width=800, height=600,
                    no_title_bar=True, no_close=True, no_collapse=True):
        # Drop target area
        with dpg.group(tag="##drop_area"):
            border_png_path = os.path.join(BASE_DIR, "border-white.png")
            if os.path.exists(border_png_path):
                from PIL import Image as PILImage
                border_img = PILImage.open(border_png_path)
                bw, bh = border_img.size
                border_raw = pil_to_dpg_bytes(border_img)
                dpg.add_static_texture(bw, bh, border_raw, tag="##border_bg",
                                       parent="##texture_registry")
                dpg.add_image("##border_bg", tag="##border_bg_widget",
                              parent="##drop_area", width=bw, height=bh,
                              pos=(0, 0))
            else:
                dpg.add_text("(border image missing)")

            dpg.add_text("Drag & drop an image here to remove its background",
                         color=(200, 200, 200, 255))
            dpg.add_text("Supported: PNG, JPG, JPEG, WebP, BMP, AVIF",
                         color=(150, 150, 150, 255))
            dpg.add_button(label="Browse Image", callback=browse_image)

        # Image display area
        with dpg.group(tag="##image_area"):
            pass

        # Progress area (shown during processing)
        with dpg.group(tag="##progress_area", show=False):
            dpg.add_text("Processing...", tag="progress_text")
            dpg.add_progress_bar(tag="progress_bar", width=300, default_value=-1.0)

        # Buttons
        with dpg.group(tag="##buttons", horizontal=True):
            dpg.add_button(label="Save As...", tag="save_btn",
                           callback=save_output, enabled=False)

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
