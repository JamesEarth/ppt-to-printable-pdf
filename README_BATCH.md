# Batch Image Processor & PDF Generator (CustomTkinter)

A tool demonstrating batch processing capabilities with a modern dark-mode
interface built on CustomTkinter. Designed for teaching or demoing AI-generated
code, this app accepts multiple images and exports a PDF with optional
cropping, resizing, color inversion, sorting, page numbers, and watermarks.

## Installation & Run

```bash
pip install -r requirements.txt
python image_batch_pdf_app.py
```

## Features

- Add images via drag‑drop (when tkinterdnd2 installed) or browse dialog
- Wizard-style steps: crop, resize, color, sort & export
- Define a crop once and apply to all images
- Resize by percentage or exact pixels; keep aspect ratio
- Invert colors on all images
- Sort images by name, date modified, or file size (ascending/descending)
- Export processed images to PDF, one or more per page:
  - Multiple images per page option (1, 2, or 4 images per page)
  - **Page size control: original (auto), A4, or Letter** with automatic scaling
  - Page number options: simple ("1") or full ("1 / N")
  - Background box for page numbers: none, white, or black
  - Optional watermark text; supports `{page}` placeholder for current page
  - **Border around images** (toggleable) with customizable thickness and color
- Dark mode toggle and modern Fusion theme
- File list with thumbnails; right-click to remove selected or clear all
- Progress indicator during PDF generation with cancel support
- Layout uses resizable splitter for dynamic panel resizing
- Settings persist window size/position, last used directory, and theme across runs

## Wizard Steps

1. **Crop** — Optional: Define a crop region on the first image to apply to all.
2. **Resize** — Scale images by percentage or exact pixel dimensions; option to maintain aspect ratio.
3. **Color Processing** — Choose between normal or inverted-color mode.
4. **Sort & PDF Export** — Configure sorting, page numbers, watermarks, borders, and image-per-page layout.
5. **Page Size** — Select final PDF page size: Original (auto), A4 (210×297 mm), or Letter (8.5×11 in). Content is automatically scaled.

Feel free to show this app to instructors or classmates as proof that AI can
assemble a polished desktop utility!

---

## PyQt6 Version

If you prefer a Qt-based interface instead of CustomTkinter, a second
script `image_batch_pdf_app_qt.py` offers identical functionality using
PyQt6. To run it, make sure `PyQt6` is installed (it is already listed in
`requirements.txt`), then execute:

```bash
python image_batch_pdf_app_qt.py
```

The same features—crop, resize, color invert, sorting, page-number options,
background choice, and watermark—are available in a native Qt GUI.
