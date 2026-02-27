"""
Batch Image Processor + PDF Generator (CustomTkinter)

Run:
1. Create a virtual environment (recommended) and install dependencies:

   pip install -r requirements.txt

2. Run the app:

   python image_batch_pdf_app.py

Dependencies (requirements.txt):
- customtkinter
- Pillow
- reportlab
- tkinterdnd2

Features:
* Drag & drop or browse for images
* Crop, resize, color invert, sort
* PDF export with page numbers (format and background color selectable)
* Optional watermark text (you can include `{page}` to inject page number)

This app provides drag-and-drop (Windows) via `tkinterdnd2`, a modern dark UI using `customtkinter`, and image processing via Pillow.

"""

import os
import math
import tempfile
import tkinter as tk
from tkinter import filedialog, messagebox
import customtkinter as ctk
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    DND_AVAILABLE = True
except Exception:
    DND_AVAILABLE = False
from PIL import Image, ImageTk, ImageOps

# Pillow resampling constant compatibility
# use getattr to avoid static analysis warnings about missing attributes
try:
    RESAMPLE_LANCZOS = Image.Resampling.LANCZOS
except Exception:
    RESAMPLE_LANCZOS = getattr(Image, "LANCZOS", getattr(Image, "BICUBIC", 1))
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader


ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("dark-blue")


class CropSelector(tk.Toplevel):
    """Popup to let user draw a crop rectangle on the first image.
    Returns crop_box in original image coordinates: (left, upper, right, lower)

    Switched to a native Tk Toplevel and Canvas because `CTkCanvas`
    may render transparently or behave oddly; this version avoids the
    "window goes transparent" issue and works with standard event
    bindings.
    """

    def __init__(self, master, pil_image):
        super().__init__(master)
        self.transient(master)
        self.title("Define Crop Area")
        self.resizable(False, False)
        self.protocol("WM_DELETE_WINDOW", self.on_cancel)

        self.pil_image = pil_image.convert("RGBA")
        self.orig_w, self.orig_h = self.pil_image.size

        # scale to fit reasonably-sized window
        max_w, max_h = 900, 700
        scale = min(1.0, max_w / self.orig_w, max_h / self.orig_h)
        self.display_w = int(self.orig_w * scale)
        self.display_h = int(self.orig_h * scale)
        self.scale = scale

        # Use a normal tk.Canvas; CTkCanvas triggered transparency issues
        self.canvas = tk.Canvas(self, width=self.display_w, height=self.display_h, cursor="cross")
        self.canvas.grid(row=0, column=0, columnspan=3)

        self.tkimage = ImageTk.PhotoImage(
            self.pil_image.resize((self.display_w, self.display_h), RESAMPLE_LANCZOS)
        )
        self.canvas.create_image(0, 0, anchor="nw", image=self.tkimage)

        self._start_x = None
        self._start_y = None
        self.rect = None
        self.crop_box = None

        # bind events on canvas itself
        self.canvas.bind("<ButtonPress-1>", self.on_button_press)
        self.canvas.bind("<B1-Motion>", self.on_move)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)

        btn_ok = ctk.CTkButton(self, text="OK", command=self.on_ok)
        btn_cancel = ctk.CTkButton(self, text="Cancel", command=self.on_cancel)
        btn_ok.grid(row=1, column=1, pady=8, padx=8, sticky="e")
        btn_cancel.grid(row=1, column=2, pady=8, padx=8, sticky="w")

        self.grab_set()
        self.wait_window(self)

    def on_button_press(self, event):
        self._start_x = event.x
        self._start_y = event.y
        if self.rect:
            self.canvas.delete(self.rect)
            self.rect = None

    def on_move(self, event):
        if self._start_x is not None and self._start_y is not None:
            if self.rect:
                self.canvas.delete(self.rect)
            self.rect = self.canvas.create_rectangle(
                self._start_x, self._start_y, event.x, event.y, outline="red", width=2
            )

    def on_release(self, event):
        if self._start_x is None or self._start_y is None:
            return
        x0, y0 = self._start_x, self._start_y
        x1, y1 = event.x, event.y
        # clamp to image bounds
        x0 = max(0, min(self.display_w, x0))
        x1 = max(0, min(self.display_w, x1))
        y0 = max(0, min(self.display_h, y0))
        y1 = max(0, min(self.display_h, y1))
        left = int(min(x0, x1) / self.scale)
        upper = int(min(y0, y1) / self.scale)
        right = int(max(x0, x1) / self.scale)
        lower = int(max(y0, y1) / self.scale)
        self.crop_box = (left, upper, right, lower)

    def on_ok(self):
        if not self.crop_box:
            messagebox.showwarning("No Selection", "Please draw a crop rectangle before clicking OK.")
            return
        self.destroy()

    def on_cancel(self):
        self.crop_box = None
        self.destroy()


class ImageBatchApp:
    def __init__(self):
        # Create root window. Use TkinterDnD when available, otherwise fall back to normal CTk.
        if DND_AVAILABLE:
            self.root = TkinterDnD.Tk()
        else:
            self.root = ctk.CTk()
        # increase scaling on high-DPI displays
        try:
            self.root.tk.call('tk', 'scaling', 1.5)
        except Exception:
            pass
        self.root.title("Batch Image Processor & PDF Generator")
        self.root.geometry("1000x700")

        self.file_paths = []
        self.crop_mode = ctk.StringVar(value="normal")
        self.crop_box = None
        self.resize_mode = ctk.StringVar(value="percent")
        self.resize_percent = ctk.IntVar(value=100)
        # use StringVar for pixel entries so blank input doesn't raise
        self.width_var = tk.StringVar(value="1000")
        self.height_var = tk.StringVar(value="1000")
        self.keep_aspect = ctk.BooleanVar(value=True)
        self.color_mode = ctk.StringVar(value="normal")
        self.sort_field = ctk.StringVar(value="name")
        self.sort_direction = ctk.StringVar(value="ascending")
        # additional options
        self.page_format = ctk.StringVar(value="simple")  # simple or full
        self.page_bg = ctk.StringVar(value="none")  # none, white, black
        self.watermark_enabled = ctk.BooleanVar(value=False)
        self.watermark_text = tk.StringVar(value="")

        # Layout
        self.main_frame = ctk.CTkFrame(self.root)
        self.main_frame.pack(fill="both", expand=True, padx=12, pady=12)

        # Top: Drag & Drop area and Browse
        top_frame = ctk.CTkFrame(self.main_frame)
        top_frame.pack(fill="x", pady=(0, 12))

        self.drop_label = ctk.CTkLabel(top_frame, text="Drag & Drop images here", height=120, font=ctk.CTkFont(size=14), fg_color=("#2b2b2b","#2b2b2b"), corner_radius=8)
        self.drop_label.pack(side="left", fill="both", expand=True, padx=(0,12))

        # register drop handler
        if DND_AVAILABLE:
            reg = getattr(self.drop_label, 'drop_target_register', None)
            if callable(reg):
                reg(DND_FILES)
            # dnd_bind may be provided by tkinterdnd2 on the widget or its internal tk widget
            bind = getattr(self.drop_label, 'dnd_bind', None)
            if callable(bind):
                bind("<<Drop>>", self.drop_into)
            else:
                inner = getattr(self.drop_label, '_label', None) or getattr(self.drop_label, 'label', None)
                if inner is not None:
                    b = getattr(inner, 'dnd_bind', None)
                    if callable(b):
                        b("<<Drop>>", self.drop_into)
        else:
            # visually indicate DnD unavailable
            self.drop_label.configure(text="Drag & Drop unavailable — use Browse Files")

        browse_btn = ctk.CTkButton(top_frame, text="Browse Files", command=self.browse_files, font=ctk.CTkFont(size=12))
        browse_btn.pack(side="right")

        # Center: Steps (wizard-like)
        steps_frame = ctk.CTkFrame(self.main_frame)
        steps_frame.pack(fill="both", expand=True)

        # Left: step buttons
        left = ctk.CTkFrame(steps_frame, width=200)
        left.pack(side="left", fill="y", padx=(0,12))

        self.step_buttons = []
        for i, name in enumerate(["1. Crop", "2. Resize", "3. Color", "4. Sort & PDF"]):
            btn = ctk.CTkButton(left, text=name, command=lambda n=i: self.show_step(n), font=ctk.CTkFont(size=12, weight="bold"))
            btn.pack(fill="x", pady=6, padx=6)
            self.step_buttons.append(btn)

        # Right: step content
        self.content = ctk.CTkFrame(steps_frame)
        self.content.pack(side="left", fill="both", expand=True)

        # Step frames
        self.frames = []
        self.create_step1()
        self.create_step2()
        self.create_step3()
        self.create_step4()

        self.show_step(0)

    # ------------------ Drag & Drop / Browse ------------------
    def drop_into(self, event):
        # event.data contains a space-separated list of paths
        raw = self.root.tk.splitlist(event.data)
        paths = [p for p in raw]
        self.add_files(paths)

    def browse_files(self):
        paths = filedialog.askopenfilenames(title="Select image files", filetypes=[("Image files","*.png;*.jpg;*.jpeg;*.bmp;*.tiff;*.webp" )])
        if paths:
            self.add_files(paths)

    def add_files(self, paths):
        added = 0
        for p in paths:
            if os.path.isfile(p):
                ext = os.path.splitext(p)[1].lower()
                if ext in (".png", ".jpg", ".jpeg", ".bmp", ".tiff", ".webp"):
                    if p not in self.file_paths:
                        self.file_paths.append(p)
                        added += 1
        messagebox.showinfo("Files Added", f"Added {added} file(s). Total: {len(self.file_paths)}")

    # ------------------ Steps UI ------------------
    def create_step1(self):
        f = ctk.CTkFrame(self.content)
        lbl = ctk.CTkLabel(f, text="Step 1 — Cropping", font=ctk.CTkFont(size=16, weight="bold"))
        lbl.pack(pady=8)

        radio_normal = ctk.CTkRadioButton(f, text="Normal (no crop)", variable=self.crop_mode, value="normal")
        radio_crop = ctk.CTkRadioButton(f, text="Crop (define area)", variable=self.crop_mode, value="crop")
        radio_normal.pack(pady=6)
        radio_crop.pack(pady=6)

        define_btn = ctk.CTkButton(f, text="Define crop area (uses first image)", command=self.define_crop)
        define_btn.pack(pady=12)

        info = ctk.CTkLabel(f, text="If you choose Crop, the rectangle you draw on the first image will be applied to all images.")
        info.pack(pady=6)

        self.frames.append(f)

    def define_crop(self):
        if not self.file_paths:
            messagebox.showwarning("No files", "Please add at least one image first.")
            return
        first = self.file_paths[0]
        with Image.open(first) as pil:
            cs = CropSelector(self.root, pil)
        if cs.crop_box:
            left, upper, right, lower = cs.crop_box
            if right <= left or lower <= upper:
                messagebox.showerror("Invalid Crop", "The defined crop area has zero width or height.\nPlease try again.")
                self.crop_box = None
            else:
                self.crop_box = cs.crop_box
                messagebox.showinfo("Crop Saved", f"Crop saved: {self.crop_box} (w={right-left}, h={lower-upper})")
        else:
            messagebox.showinfo("Crop Cancelled", "No crop was defined.")

    def create_step2(self):
        f = ctk.CTkFrame(self.content)
        lbl = ctk.CTkLabel(f, text="Step 2 — Resizing", font=ctk.CTkFont(size=16, weight="bold"))
        lbl.pack(pady=8)

        mode_frame = ctk.CTkFrame(f)
        mode_frame.pack(pady=6)
        rb_percent = ctk.CTkRadioButton(mode_frame, text="Percentage", variable=self.resize_mode, value="percent", command=self.update_resize_mode)
        rb_pixels = ctk.CTkRadioButton(mode_frame, text="Exact Pixels", variable=self.resize_mode, value="pixels", command=self.update_resize_mode)
        rb_percent.pack(side="left", padx=12)
        rb_pixels.pack(side="left", padx=12)

        # Percentage
        pct_frame = ctk.CTkFrame(f)
        pct_frame.pack(pady=8)
        pct_entry = ctk.CTkEntry(pct_frame, width=80, textvariable=self.resize_percent)
        pct_entry.pack(side="left", padx=8)
        pct_label = ctk.CTkLabel(pct_frame, text="% (100 = original)")
        pct_label.pack(side="left")

        # Pixels
        pix_frame = ctk.CTkFrame(f)
        pix_frame.pack(pady=8)
        # add simple numeric validation (allow empty)
        def validate_num(new):
            return new == "" or new.isdigit()
        vcmd = (self.root.register(validate_num), '%P')
        width_entry = ctk.CTkEntry(pix_frame, width=100, textvariable=self.width_var, validate="key", validatecommand=vcmd)
        height_entry = ctk.CTkEntry(pix_frame, width=100, textvariable=self.height_var, validate="key", validatecommand=vcmd)
        width_entry.pack(side="left", padx=6)
        height_entry.pack(side="left", padx=6)
        pix_label = ctk.CTkLabel(pix_frame, text="Width  Height")
        pix_label.pack(side="left", padx=6)

        kar = ctk.CTkCheckBox(f, text="Keep Aspect Ratio", variable=self.keep_aspect, command=self.on_keep_aspect_toggle)
        kar.pack(pady=6)

        # Bind changes to width/height for aspect ratio
        def on_width_change(var, index, mode):
            if self.keep_aspect.get():
                try:
                    w = int(self.width_var.get())
                except Exception:
                    return
                # estimate based on first image aspect
                if self.file_paths:
                    with Image.open(self.file_paths[0]) as im:
                        ow, oh = im.size
                        h = max(1, int(round(w * (oh / ow))))
                        self.height_var.set(str(h))

        def on_height_change(var, index, mode):
            if self.keep_aspect.get():
                try:
                    h = int(self.height_var.get())
                except Exception:
                    return
                if self.file_paths:
                    with Image.open(self.file_paths[0]) as im:
                        ow, oh = im.size
                        w = max(1, int(round(h * (ow / oh))))
                        self.width_var.set(str(w))

        # Trace variables
        self.width_var.trace_add('write', on_width_change)
        self.height_var.trace_add('write', on_height_change)

        self.frames.append(f)

    def update_resize_mode(self):
        # nothing fancy needed; values already in variables
        pass

    def on_keep_aspect_toggle(self):
        # if turned on, sync height to width immediately
        if self.keep_aspect.get() and self.file_paths:
            try:
                w = int(self.width_var.get())
                with Image.open(self.file_paths[0]) as im:
                    ow, oh = im.size
                    h = max(1, int(round(w * (oh / ow))))
                    self.height_var.set(str(h))
            except Exception:
                pass

    def create_step3(self):
        f = ctk.CTkFrame(self.content)
        lbl = ctk.CTkLabel(f, text="Step 3 — Color Processing", font=ctk.CTkFont(size=16, weight="bold"))
        lbl.pack(pady=8)

        rb_normal = ctk.CTkRadioButton(f, text="Normal", variable=self.color_mode, value="normal")
        rb_invert = ctk.CTkRadioButton(f, text="Invert Colors", variable=self.color_mode, value="invert")
        rb_normal.pack(pady=6)
        rb_invert.pack(pady=6)

        info = ctk.CTkLabel(f, text="Invert will produce negatives for each image.")
        info.pack(pady=6)

        self.frames.append(f)

    def create_step4(self):
        f = ctk.CTkFrame(self.content)
        lbl = ctk.CTkLabel(f, text="Step 4 — Sorting & PDF Export", font=ctk.CTkFont(size=16, weight="bold"))
        lbl.pack(pady=8)

        sort_frame = ctk.CTkFrame(f)
        sort_frame.pack(pady=6)
        sort_dropdown = ctk.CTkOptionMenu(sort_frame, values=["File Name","Date Modified","File Size"], command=self.on_sort_choice)
        sort_dropdown.set("File Name")
        sort_dropdown.pack(side="left", padx=8)

        dir_dropdown = ctk.CTkOptionMenu(sort_frame, values=["Ascending","Descending"], command=self.on_sort_dir)
        dir_dropdown.set("Ascending")
        dir_dropdown.pack(side="left", padx=8)

        # page number format
        fmt_frame = ctk.CTkFrame(f)
        fmt_frame.pack(pady=6)
        fmt_label = ctk.CTkLabel(fmt_frame, text="Page numbers:")
        fmt_label.pack(side="left", padx=(0,6))
        fmt_menu = ctk.CTkOptionMenu(fmt_frame, values=["Simple","1 of N"], command=self.on_page_format)
        fmt_menu.set("Simple")
        fmt_menu.pack(side="left", padx=6)

        # background color
        bg_frame = ctk.CTkFrame(f)
        bg_frame.pack(pady=6)
        bg_label = ctk.CTkLabel(bg_frame, text="Number bg:")
        bg_label.pack(side="left", padx=(0,6))
        bg_menu = ctk.CTkOptionMenu(bg_frame, values=["None","White","Black"], command=self.on_bg_choice)
        bg_menu.set("None")
        bg_menu.pack(side="left", padx=6)

        # watermark
        wm_frame = ctk.CTkFrame(f)
        wm_frame.pack(pady=6)
        wm_chk = ctk.CTkCheckBox(wm_frame, text="Watermark", variable=self.watermark_enabled, command=self.on_watermark_toggle)
        wm_chk.pack(side="left", padx=(0,6))
        wm_entry = ctk.CTkEntry(wm_frame, width=200, textvariable=self.watermark_text, placeholder_text="Text or leave blank")
        wm_entry.pack(side="left", padx=6)

        gen_btn = ctk.CTkButton(f, text="Generate PDF", command=self.generate_pdf)
        gen_btn.pack(pady=12)

        self.frames.append(f)

    def on_sort_choice(self, val):
        if val == "File Name":
            self.sort_field.set("name")
        elif val == "Date Modified":
            self.sort_field.set("mtime")
        elif val == "File Size":
            self.sort_field.set("size")

    def on_sort_dir(self, val):
        self.sort_direction.set("ascending" if val=="Ascending" else "descending")

    def on_page_format(self, val):
        self.page_format.set("simple" if val=="Simple" else "full")

    def on_bg_choice(self, val):
        lower = val.lower()
        self.page_bg.set(lower if lower in ("none","white","black") else "none")

    def on_watermark_toggle(self):
        # nothing to do, watermark_enabled variable already updated
        pass

    def show_step(self, idx):
        # clear
        for child in self.content.winfo_children():
            child.pack_forget()
        # pack the desired frame
        frame = self.frames[idx]
        frame.pack(fill="both", expand=True)

    # ------------------ Processing + Export ------------------
    def process_image(self, im: Image.Image) -> Image.Image:
        # im is PIL Image
        # Crop
        if self.crop_mode.get() == "crop" and self.crop_box:
            try:
                l, u, r, b = self.crop_box
                if r > l and b > u:
                    im = im.crop(self.crop_box)
            except Exception:
                pass
        # Resize
        if self.resize_mode.get() == "percent":
            pct = max(1, int(self.resize_percent.get()))
            if pct != 100:
                w = max(1, int(round(im.width * (pct / 100.0))))
                h = max(1, int(round(im.height * (pct / 100.0))))
                im = im.resize((w, h), RESAMPLE_LANCZOS)
        else:
            try:
                w = int(self.width_var.get())
                h = int(self.height_var.get())
                if w > 0 and h > 0:
                    im = im.resize((w, h), RESAMPLE_LANCZOS)
            except Exception:
                # invalid/empty values are ignored, leave image size unchanged
                pass
        # Color invert
        if self.color_mode.get() == "invert":
            # ensure RGB
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            im = ImageOps.invert(im.convert("RGB"))
        else:
            if im.mode == "RGBA":
                # flatten alpha onto white
                bg = Image.new("RGB", im.size, (255,255,255))
                bg.paste(im, mask=im.split()[3])
                im = bg
            elif im.mode != "RGB":
                im = im.convert("RGB")
        return im

    def sort_files(self):
        key = self.sort_field.get()
        rev = (self.sort_direction.get() == "descending")
        if key == "name":
            self.file_paths.sort(key=lambda p: os.path.basename(p).lower(), reverse=rev)
        elif key == "mtime":
            self.file_paths.sort(key=lambda p: os.path.getmtime(p), reverse=rev)
        elif key == "size":
            self.file_paths.sort(key=lambda p: os.path.getsize(p), reverse=rev)

    def generate_pdf(self):
        if not self.file_paths:
            messagebox.showwarning("No images", "Please add images before exporting.")
            return
        if self.crop_mode.get() == "crop" and not self.crop_box:
            messagebox.showwarning("Crop not defined", "You selected Crop but have not defined an area.\nPlease use Step 1 to draw a rectangle before proceeding.")
            return
        out_path = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF files","*.pdf")], title="Save PDF as")
        if not out_path:
            return

        # sort files
        self.sort_files()

        try:
            c = None
            total = len(self.file_paths)
            for idx, p in enumerate(self.file_paths, start=1):
                with Image.open(p) as im:
                    proc = self.process_image(im.copy())
                    # use image size as page size (treat pixels as points)
                    w_pt = proc.width
                    h_pt = proc.height
                    if c is None:
                        c = canvas.Canvas(out_path, pagesize=(w_pt, h_pt))
                    else:
                        c.setPageSize((w_pt, h_pt))
                    ir = ImageReader(proc)
                    c.drawImage(ir, 0, 0, width=w_pt, height=h_pt)

                    # watermark if requested
                    if self.watermark_enabled.get() and self.watermark_text.get().strip():
                        wm = self.watermark_text.get().strip()
                        if "{page}" in wm:
                            wm = wm.replace("{page}", str(idx))
                        c.saveState()
                        c.setFont("Helvetica", 40)
                        c.setFillColorRGB(0.8, 0.8, 0.8)
                        # center
                        cx = w_pt / 2
                        cy = h_pt / 2
                        c.drawCentredString(cx, cy, wm)
                        c.restoreState()

                    # page number bottom-right
                    c.setFont("Helvetica", 12)
                    margin = 20
                    if self.page_format.get() == "full":
                        text = f"{idx} / {total}"
                    else:
                        text = f"{idx}"
                    tx_width = c.stringWidth(text, "Helvetica", 12)
                    # background box
                    if self.page_bg.get() in ("white","black"):
                        c.saveState()
                        if self.page_bg.get() == "white":
                            c.setFillColorRGB(1,1,1)
                            text_col = (0,0,0)
                        else:
                            c.setFillColorRGB(0,0,0)
                            text_col = (1,1,1)
                        box_w = tx_width + 10
                        box_h = 16
                        x = w_pt - box_w - margin
                        y = margin/2 - 2
                        c.rect(x, y, box_w, box_h, stroke=0, fill=1)
                        c.setFillColorRGB(*text_col)
                        c.restoreState()
                    c.drawString(w_pt - tx_width - margin, margin/2, text)
                    c.showPage()
            if c:
                c.save()
            messagebox.showinfo("PDF Generated", f"Saved to: {out_path}")
        except Exception as e:
            messagebox.showerror("Error", f"Failed to generate PDF:\n{e}")


if __name__ == "__main__":
    app = ImageBatchApp()
    # mainloop on TkinterDnD root
    app.root.mainloop()
