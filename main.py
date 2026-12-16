#!/usr/bin/env python3
"""rembg-imgui: A lightweight GUI for background removal using Dear PyGui and rembg."""

import os
import threading
import tempfile
from pathlib import Path

import dearpygui.dearpygui as dpg
from PIL import Image
import rembg

VERSION = "0.1.0"


def pil_to_rgba_bytes(pil_img):
    """Convert PIL Image to raw RGBA bytes."""
    if pil_img.mode != "RGBA":
        pil_img = pil_img.convert("RGBA")
    return pil_img.tobytes("raw", "RGBA")


def bytes_to_pil(raw_bytes, width, height):
    """Convert raw RGBA bytes back to PIL Image."""
    return Image.frombytes("RGBA", (width, height), raw_bytes)


# ── Global state ──────────────────────────────────────────────────
state = {
    "input_image": None,
    "output_image": None,
    "processing": False,
}


# ── Drop callback ─────────────────────────────────────────────────
def on_drop_callback(sender, data):
    global state

    if state["processing"]:
        return

    raw = data.get("file_path_name", "")
    if not raw:
        return

    filenames = raw if isinstance(raw, list) else [raw]

    for filepath in filenames:
        filepath = str(filepath)
        if not os.path.exists(filepath):
            continue
        if not filepath.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
            continue

        try:
            pil_img = Image.open(filepath)
        except Exception as exc:
            print(f"Failed to open {filepath}: {exc}")
            continue

        state["input_image"] = pil_img
        state["input_image_path"] = filepath
        state["output_image"] = None
        state["processing"] = False

        raw_bytes = pil_to_rgba_bytes(pil_img)
        w, h = pil_img.size

        with dpg.texture_registry(tag="##texture_registry"):
            dpg.add_static_texture(w, h, raw_bytes, tag="##input_texture")

        if dpg.does_item_exist("##input_img"):
            dpg.delete_item("##input_img")

        dpg.add_image(
            "##input_texture",
            label="Input",
            tag="##input_img",
            parent="##image_area",
        )

        if dpg.does_item_exist("##output_img"):
            dpg.delete_item("##output_img")

        print(f"Loaded image: {filepath}")


# ── Start processing (background thread) ──────────────────────────
def start_processing():
    global state

    if state["processing"] or state["input_image"] is None:
        return

    state["processing"] = True

    if not dpg.does_item_exist("progress_bar"):
        dpg.add_progress_bar(
            tag="progress_bar",
            parent="##main_window",
            width=300,
            default_value=-1.0,  # indeterminate spinning bar
        )
    if not dpg.does_item_exist("progress_text"):
        dpg.add_text("Processing...", tag="progress_text", parent="##main_window")

    dpg.set_value("progress_bar", 0.0)
    dpg.set_item_label("progress_text", "Processing...")

    # Run rembg in background thread
    input_path = state.get("input_image_path")
    if input_path:
        threading.Thread(
            target=remove_background,
            args=(input_path, on_processing_complete),
            daemon=True,
        ).start()


# ── Background removal function ───────────────────────────────────
def remove_background(input_path, callback):
    """Remove background using rembg in a background thread."""
    try:
        with open(input_path, "rb") as f:
            input_data = f.read()

        output_data = rembg.remove(input_data)

        # Save to temporary file
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp.write(output_data)
            temp_output_path = tmp.name

        callback(success=True, output_path=temp_output_path)
    except Exception as e:
        callback(success=False, error=str(e))


# ── Complete processing ───────────────────────────────────────────
def on_processing_complete(success, output_path=None, error=None):
    global state

    state["processing"] = False

    if dpg.does_item_exist("progress_bar"):
        dpg.delete_item("progress_bar")
    if dpg.does_item_exist("progress_text"):
        dpg.delete_item("progress_text")

    if success and output_path:
        try:
            output_img = Image.open(output_path)
            state["output_image"] = output_img

            raw_bytes = pil_to_rgba_bytes(output_img)
            w, h = output_img.size

            with dpg.texture_registry(tag="##texture_registry"):
                dpg.add_static_texture(w, h, raw_bytes, tag="##output_texture")

            if dpg.does_item_exist("##output_img"):
                dpg.delete_item("##output_img")

            dpg.add_image(
                "##output_texture",
                label="Output",
                tag="##output_img",
                parent="##image_area",
            )

            out_dir = Path.home() / "rembg-imgui-outputs"
            out_dir.mkdir(exist_ok=True)
            final_name = Path(output_path).name
            final_path = out_dir / f"output_{final_name}"
            output_img.save(final_path)
            print(f"Saved output to: {final_path}")

            # Cleanup temp file
            try:
                os.unlink(output_path)
            except OSError:
                pass

        except Exception as e:
            print(f"Error loading output image: {e}")
            state["output_image"] = None

    elif error:
        print(f"Error during processing: {error}")


# ── Save output via dialog ────────────────────────────────────────
def save_output():
    global state

    if state["output_image"] is None:
        return

    try:
        from tkinter import filedialog
        filepath = filedialog.asksaveasfilename(
            defaultextension=".png",
            filetypes=[("PNG Image", "*.png"), ("JPEG Image", "*.jpg")],
        )
        if filepath:
            state["output_image"].save(filepath)
            print(f"Saved to: {filepath}")
    except Exception as e:
        print(f"Save error: {e}")


# ── Main ──────────────────────────────────────────────────────────
if __name__ == "__main__":
    dpg.create_context()
    dpg.create_viewport(title=f"rembg-imgui {VERSION}", width=800, height=600)
    dpg.set_global_font_scale(1.2)

    with dpg.window(label="rembg-imgui", tag="##main_window", width=800, height=600):
        with dpg.group(tag="##drop_area", payload_type="image"):
            dpg.add_text("Drag & drop an image here to remove its background")
            dpg.add_text("Supported: PNG, JPG, JPEG, WebP, BMP")
            dpg.add_button(label="Remove Background", callback=start_processing)
        with dpg.group(tag="##image_area"):
            pass
        with dpg.group(tag="##progress_area", show=False):
            dpg.add_progress_bar(tag="progress_bar", parent="##main_window", width=300)
            dpg.add_text("Ready", tag="progress_text", parent="##main_window")
        with dpg.group(tag="##buttons", horizontal=True):
            dpg.add_button(label="Remove Background", callback=start_processing)
            dpg.add_button(label="Save As...", callback=save_output)

    dpg.setup_dearpygui()
    dpg.show_viewport()
    dpg.start_dearpygui()