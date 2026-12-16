#!/usr/bin/env python3
"""Generate a simple window icon for the rembg GUI."""
import os
from PIL import Image, ImageDraw

def generate_icon():
    size = 256
    img = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    
    # Draw checkered background (representing transparency)
    check_size = 16
    for y in range(0, size, check_size):
        for x in range(0, size, check_size):
            if (x // check_size + y // check_size) % 2 == 0:
                color = (200, 200, 200, 255)
            else:
                color = (150, 150, 150, 255)
            draw.rectangle([x, y, x + check_size - 1, y + check_size - 1], fill=color)
    
    # Draw a foreground silhouette (simple person-like shape)
    # Center of image
    cx, cy = size // 2, size // 2
    # Head
    head_radius = 30
    draw.ellipse([cx - head_radius, cy - 80 - head_radius, cx + head_radius, cy - 80 + head_radius], fill=(50, 50, 50, 255))
    # Body
    draw.rectangle([cx - 40, cy - 40, cx + 40, cy + 40], fill=(50, 50, 50, 255))
    # Arms
    draw.rectangle([cx - 60, cy - 30, cx - 40, cy + 10], fill=(50, 50, 50, 255))
    draw.rectangle([cx + 40, cy - 30, cx + 60, cy + 10], fill=(50, 50, 50, 255))
    # Legs
    draw.rectangle([cx - 20, cy + 40, cx - 5, cy + 80], fill=(50, 50, 50, 255))
    draw.rectangle([cx + 5, cy + 40, cx + 20, cy + 80], fill=(50, 50, 50, 255))
    
    # Save as PNG
    img.save('icon.png')
    # Save as ICO (Windows icon) with multiple sizes
    ico_sizes = [(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    img.save('icon.ico', sizes=ico_sizes)
    print("Generated icon.png and icon.ico")

if __name__ == '__main__':
    generate_icon()