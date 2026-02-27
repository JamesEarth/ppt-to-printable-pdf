"""
Batch Image Processor & PDF Generator (PyQt6)

Run:
    pip install -r requirements.txt
    python image_batch_pdf_app_qt.py

This is an alternative to the CustomTkinter app using PyQt6.
Features mirror the original: drag/drop, wizard steps, crop, resize,
color invert, sorting, PDF export with page numbers and watermarks.
"""

import sys
import os
from pathlib import Path
from PyQt6 import QtWidgets, QtGui, QtCore
from PyQt6.QtCore import QSettings
from PIL import Image, ImageOps
from PIL.ImageQt import ImageQt
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from reportlab.lib.pagesizes import A4, LETTER

# compatibility for resampling constant
try:
    RESAMPLE_LANCZOS = Image.Resampling.LANCZOS
except Exception:
    RESAMPLE_LANCZOS = getattr(Image, "LANCZOS", getattr(Image, "BICUBIC", 1))


class CropDialog(QtWidgets.QDialog):
    def __init__(self, parent, pil_image):
        super().__init__(parent)
        self.setWindowTitle("Define Crop Area")
        self.crop_box = None
        self.orig = pil_image.convert("RGBA")
        self.orig_w, self.orig_h = self.orig.size
        max_w, max_h = 900, 700
        scale = min(1.0, max_w / self.orig_w, max_h / self.orig_h)
        self.scale = scale
        self.display_w = int(self.orig_w * scale)
        self.display_h = int(self.orig_h * scale)

        qim = ImageQt(self.orig.resize((self.display_w, self.display_h), RESAMPLE_LANCZOS))
        pix = QtGui.QPixmap.fromImage(qim)
        
        # Use custom label class for event handling
        self.label = CropLabel(pix, self)
        self.label.setFixedSize(self.display_w, self.display_h)

        self.rubber = QtWidgets.QRubberBand(QtWidgets.QRubberBand.Shape.Rectangle, self.label)
        self.origin = QtCore.QPoint()
        self.label.set_rubber(self.rubber)
        self.label.set_dialog(self)

        layout = QtWidgets.QVBoxLayout()
        layout.addWidget(self.label)
        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)
        self.setLayout(layout)

    def get_crop(self):
        return self.crop_box


class CropLabel(QtWidgets.QLabel):
    """Label that handles mouse events for crop selection."""
    def __init__(self, pixmap, dialog):
        super().__init__()
        self.setPixmap(pixmap)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
        self.dialog = dialog
        self.rubber = None
        self.origin = QtCore.QPoint()

    def set_rubber(self, rubber):
        self.rubber = rubber

    def set_dialog(self, dialog):
        self.dialog = dialog

    def mousePressEvent(self, event):
        self.origin = event.pos()
        if self.rubber:
            self.rubber.setGeometry(QtCore.QRect(self.origin, QtCore.QSize()))
            self.rubber.show()

    def mouseMoveEvent(self, event):
        if not self.origin.isNull() and self.rubber:
            rect = QtCore.QRect(self.origin, event.pos()).normalized()
            rect &= QtCore.QRect(0, 0, self.width(), self.height())
            self.rubber.setGeometry(rect)

    def mouseReleaseEvent(self, event):
        if not self.origin.isNull() and self.rubber and self.dialog:
            rect = self.rubber.geometry()
            scale = self.dialog.scale
            left = int(rect.left() / scale)
            upper = int(rect.top() / scale)
            right = int(rect.right() / scale)
            lower = int(rect.bottom() / scale)
            if right > left and lower > upper:
                self.dialog.crop_box = (left, upper, right, lower)


class DropLabel(QtWidgets.QLabel):
    def __init__(self, parent_window):
        super().__init__()
        self.setAcceptDrops(True)
        self.setStyleSheet(
            "background-color: #2b2b2b; border: 2px dashed #555; color: #fff;"
            " font-size: 14pt; qproperty-alignment: AlignCenter;"
        )
        self.setText("Drag & Drop images here")
        self.main_window = parent_window

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = []
        for url in event.mimeData().urls():
            paths.append(url.toLocalFile())
        if self.main_window:
            self.main_window.add_files(paths)


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Batch Image Processor & PDF Generator (PyQt6)")
        # restore geometry from previous run
        self.settings = QSettings("MyCompany", "ImageBatchPDF")
        geom = self.settings.value("windowGeometry")
        if geom:
            self.restoreGeometry(geom)
        else:
            self.resize(1000, 700)
        # restore theme setting
        dark = self.settings.value("darkMode", False, type=bool)
        if dark:
            self.dark_action.setChecked(True)
            self.set_dark_mode(True)

        self.file_paths = []
        # widget showing list of files with thumbnails
        self.list_widget = QtWidgets.QListWidget()
        self.list_widget.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list_widget.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.list_widget.customContextMenuRequested.connect(self.show_list_context)
        self.crop_mode = "normal"  # or 'crop'
        self.crop_box: tuple | None = None
        self.resize_mode = "percent"
        self.resize_percent = 100
        self.width_val = 1000
        self.height_val = 1000
        self.keep_aspect = True
        self.color_mode = "normal"
        self.sort_field = "name"
        self.sort_direction = "ascending"

        self.page_format = "simple"  # "full"
        self.page_bg = "none"  # none/white/black
        self.watermark_enabled = False
        self.watermark_text = ""
        # new features
        self.images_per_page = 1          # 1,2 or 4 images per PDF page
        self.page_num_font = 12           # font size for page numbers
        # border options
        self.border_enabled = False       # whether to draw border around each image
        self.border_width = 1             # border thickness in points
        self.border_color = (0, 0, 0)     # RGB tuple normalized 0-1 (default black)
        # step 5: page sizing and margins
        self.page_size = "a4"           # "a4" or "letter" (auto mode now always treated as A4)
        self.page_margin_horizontal = 20  # horizontal (left/right) margin in points
        self.page_margin_vertical = 36    # vertical (top/bottom) margin in points
        self.duplex_mode = False          # for two-PDF duplex printing

        central = QtWidgets.QWidget()
        self.setCentralWidget(central)
        vlayout: QtWidgets.QVBoxLayout = QtWidgets.QVBoxLayout(central)  # type: ignore
        # menu bar with view options
        menubar: QtWidgets.QMenuBar | None = self.menuBar()
        if menubar is None:
            menubar = QtWidgets.QMenuBar(self)
            self.setMenuBar(menubar)
        viewMenu: QtWidgets.QMenu = menubar.addMenu("&View")  # type: ignore
        self.dark_action = QtGui.QAction("Dark Mode", self)
        self.dark_action.setCheckable(True)
        self.dark_action.toggled.connect(self.set_dark_mode)
        viewMenu.addAction(self.dark_action)
        # top area: drag/drop and browse button
        top_layout: QtWidgets.QHBoxLayout = QtWidgets.QHBoxLayout()  # type: ignore
        self.drop_label = DropLabel(self)
        top_layout.addWidget(self.drop_label, 1)
        browse_btn = QtWidgets.QPushButton("Browse Files")
        browse_btn.clicked.connect(self.browse_files)
        top_layout.addWidget(browse_btn)
        vlayout.addLayout(top_layout)
        # file list under top area
        vlayout.addWidget(self.list_widget)
        # main content area below using splitter so layout is adjustable
        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        # side controls will go in left widget later
        main_side = QtWidgets.QWidget()
        main_side.setLayout(QtWidgets.QVBoxLayout())  # type: ignore
        splitter.addWidget(main_side)
        # stack will be placed in right pane
        rightpane = QtWidgets.QWidget()
        rightpane.setLayout(QtWidgets.QVBoxLayout())  # type: ignore
        splitter.addWidget(rightpane)  # placeholder
        main_layout = QtWidgets.QHBoxLayout()
        main_layout.addWidget(splitter)
        vlayout.addLayout(main_layout)

        side_layout: QtWidgets.QVBoxLayout = QtWidgets.QVBoxLayout()  # type: ignore
        self.step_buttons = []
        for i, name in enumerate(["1. Crop", "2. Resize", "3. Color", "4. Sort & PDF", "5. Page Size"]):
            btn = QtWidgets.QPushButton(name)
            btn.setFont(QtGui.QFont(None, 12, QtGui.QFont.Weight.Bold))
            btn.clicked.connect(lambda checked, n=i: self.show_step(n))
            side_layout.addWidget(btn)
            self.step_buttons.append(btn)
        side_layout.addStretch()


        self.stack = QtWidgets.QStackedWidget()
        # now that splitter exists, insert side_layout and stack properly
        # left pane is index 0, right pane index1
        # add side_layout to left pane
        left_widget = splitter.widget(0)
        if left_widget is not None:
            left_layout = left_widget.layout()
            if left_layout is not None:
                left_layout.addLayout(side_layout)  # type: ignore
        # configure right pane
        right_widget = splitter.widget(1)
        if right_widget is not None:
            right_layout = right_widget.layout()
            if right_layout is None:
                right_layout = QtWidgets.QVBoxLayout()  # type: ignore
                right_widget.setLayout(right_layout)  # type: ignore
            right_layout.addWidget(self.stack, 1)  # type: ignore

        # step1
        self.create_step1()
        self.create_step2()
        self.create_step3()
        self.create_step4()
        self.create_step5()
        self.show_step(0)

    def show_step(self, idx):
        if 0 <= idx < self.stack.count():
            self.stack.setCurrentIndex(idx)

    def add_files(self, paths):
        added = 0
        for p in paths:
            if os.path.isfile(p) and p.lower().endswith(('.png','.jpg','.jpeg','.bmp','.tiff','.webp')):
                if p not in self.file_paths:
                    self.file_paths.append(p)
                    added += 1
                    # add to list widget with thumbnail
                    item = QtWidgets.QListWidgetItem(os.path.basename(p))
                    try:
                        thumb = QtGui.QPixmap(p).scaled(64,64, QtCore.Qt.AspectRatioMode.KeepAspectRatio, QtCore.Qt.TransformationMode.SmoothTransformation)
                        item.setIcon(QtGui.QIcon(thumb))
                    except Exception:
                        pass
                    self.list_widget.addItem(item)
        QtWidgets.QMessageBox.information(self, "Files Added", f"Added {added} file(s). Total: {len(self.file_paths)}")

    def browse_files(self):
        start = self.settings.value("lastDir", "") or ""
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Select image files",
            start, "Images (*.png *.jpg *.jpeg *.bmp *.tiff *.webp)")
        if files:
            self.settings.setValue("lastDir", os.path.dirname(files[0]))
            self.add_files(files)

    def show_list_context(self, pos):
        menu = QtWidgets.QMenu(self.list_widget)
        remove_act = menu.addAction("Remove Selected")
        clear_act = menu.addAction("Clear All")
        vw = self.list_widget.viewport()
        if vw is not None:
            global_pos = vw.mapToGlobal(pos)
        else:
            global_pos = pos
        act = menu.exec(global_pos)
        if act == remove_act:
            self.remove_selected()
        elif act == clear_act:
            self.clear_list()

    def remove_selected(self):
        for item in self.list_widget.selectedItems():
            idx = self.list_widget.row(item)
            self.list_widget.takeItem(idx)
            if idx < len(self.file_paths):
                self.file_paths.pop(idx)

    def clear_list(self):
        self.list_widget.clear()
        self.file_paths.clear()

    def create_step1(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        lbl = QtWidgets.QLabel("Step 1 — Cropping")
        lbl.setFont(QtGui.QFont(None, 16, QtGui.QFont.Weight.Bold))
        layout.addWidget(lbl)
        group = QtWidgets.QButtonGroup(page)
        rb_norm = QtWidgets.QRadioButton("Normal (no crop)")
        rb_crop = QtWidgets.QRadioButton("Crop (define area)")
        group.addButton(rb_norm)
        group.addButton(rb_crop)
        rb_norm.setChecked(True)
        rb_norm.toggled.connect(lambda v: self.set_crop_mode('normal' if v else 'crop'))
        layout.addWidget(rb_norm)
        layout.addWidget(rb_crop)
        btn = QtWidgets.QPushButton("Define crop area (uses first image)")
        btn.clicked.connect(self.define_crop)
        layout.addWidget(btn)
        info = QtWidgets.QLabel("If you choose Crop, the rectangle you draw on the first image will be applied to all images.")
        layout.addWidget(info)
        layout.addStretch()
        self.stack.addWidget(page)

    def set_crop_mode(self, mode):
        self.crop_mode = mode

    def define_crop(self):
        if not self.file_paths:
            QtWidgets.QMessageBox.warning(self, "No files", "Please add at least one image first.")
            return
        first = self.file_paths[0]
        with Image.open(first) as pil:
            dlg = CropDialog(self, pil)
        # Show dialog modally and wait for user
        dlg.exec()
        c = dlg.get_crop()
        if c is not None:
            left, upper, right, lower = tuple(c)
            if right <= left or lower <= upper:
                QtWidgets.QMessageBox.critical(self, "Invalid Crop", "The defined crop area has zero width or height.\nPlease try again.")
                self.crop_box = None
            else:
                self.crop_box = c
                QtWidgets.QMessageBox.information(self, "Crop Saved", f"Crop saved: {self.crop_box} (w={right-left}, h={lower-upper})")
        else:
            QtWidgets.QMessageBox.information(self, "Crop Cancelled", "No crop was defined.")

    def create_step2(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        lbl = QtWidgets.QLabel("Step 2 — Resizing")
        lbl.setFont(QtGui.QFont(None, 16, QtGui.QFont.Weight.Bold))
        layout.addWidget(lbl)
        mode_layout = QtWidgets.QHBoxLayout()
        rb_pct = QtWidgets.QRadioButton("Percentage")
        rb_pix = QtWidgets.QRadioButton("Exact Pixels")
        rb_pct.setChecked(True)
        rb_pct.toggled.connect(lambda v: self.set_resize_mode('percent' if v else 'pixels'))
        mode_layout.addWidget(rb_pct)
        mode_layout.addWidget(rb_pix)
        layout.addLayout(mode_layout)
        pct_layout = QtWidgets.QHBoxLayout()
        self.pct_entry = QtWidgets.QLineEdit(str(self.resize_percent))
        self.pct_entry.setValidator(QtGui.QIntValidator(1,10000))
        pct_layout.addWidget(self.pct_entry)
        pct_layout.addWidget(QtWidgets.QLabel("% (100 = original)"))
        layout.addLayout(pct_layout)
        pix_layout = QtWidgets.QHBoxLayout()
        self.width_entry = QtWidgets.QLineEdit(str(self.width_val))
        self.width_entry.setValidator(QtGui.QIntValidator(1,10000))
        self.height_entry = QtWidgets.QLineEdit(str(self.height_val))
        self.height_entry.setValidator(QtGui.QIntValidator(1,10000))
        pix_layout.addWidget(QtWidgets.QLabel("Width"))
        pix_layout.addWidget(self.width_entry)
        pix_layout.addWidget(QtWidgets.QLabel("Height"))
        pix_layout.addWidget(self.height_entry)
        layout.addLayout(pix_layout)
        self.kar_check = QtWidgets.QCheckBox("Keep Aspect Ratio")
        self.kar_check.setChecked(self.keep_aspect)
        self.kar_check.toggled.connect(self.on_keep_aspect_toggle)
        layout.addWidget(self.kar_check)
        # connect value change
        self.width_entry.textChanged.connect(self.on_width_change)
        self.height_entry.textChanged.connect(self.on_height_change)
        layout.addStretch()
        self.stack.addWidget(page)

    def set_resize_mode(self, mode):
        self.resize_mode = mode

    def on_width_change(self, text):
        if self.keep_aspect and text.isdigit() and self.file_paths:
            w = int(text)
            with Image.open(self.file_paths[0]) as im:
                ow, oh = im.size
                h = max(1, int(round(w * (oh/ow))))
                self.height_entry.setText(str(h))

    def on_height_change(self, text):
        if self.keep_aspect and text.isdigit() and self.file_paths:
            h = int(text)
            with Image.open(self.file_paths[0]) as im:
                ow, oh = im.size
                w = max(1, int(round(h * (ow/oh))))
                self.width_entry.setText(str(w))

    def on_keep_aspect_toggle(self, val):
        self.keep_aspect = val
        if val and self.file_paths and self.width_entry.text().isdigit():
            self.on_width_change(self.width_entry.text())

    def create_step3(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        lbl = QtWidgets.QLabel("Step 3 — Color Processing")
        lbl.setFont(QtGui.QFont(None, 16, QtGui.QFont.Weight.Bold))
        layout.addWidget(lbl)
        self.rb_color_norm = QtWidgets.QRadioButton("Normal")
        self.rb_color_inv = QtWidgets.QRadioButton("Invert Colors")
        self.rb_color_norm.setChecked(True)
        self.rb_color_norm.toggled.connect(lambda v: self.set_color_mode('normal' if v else 'invert'))
        layout.addWidget(self.rb_color_norm)
        layout.addWidget(self.rb_color_inv)
        layout.addStretch()
        self.stack.addWidget(page)

    def set_color_mode(self, mode):
        self.color_mode = mode

    def create_step4(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        lbl = QtWidgets.QLabel("Step 4 — Sorting & PDF Export")
        lbl.setFont(QtGui.QFont(None, 16, QtGui.QFont.Weight.Bold))
        layout.addWidget(lbl)
        sort_layout = QtWidgets.QHBoxLayout()
        self.sort_combo = QtWidgets.QComboBox()
        self.sort_combo.addItems(["File Name","Date Modified","File Size"])
        self.sort_combo.currentIndexChanged.connect(self.on_sort_choice)
        sort_layout.addWidget(self.sort_combo)
        self.dir_combo = QtWidgets.QComboBox()
        self.dir_combo.addItems(["Ascending","Descending"])
        self.dir_combo.currentIndexChanged.connect(self.on_sort_dir)
        sort_layout.addWidget(self.dir_combo)
        layout.addLayout(sort_layout)
        fmt_layout = QtWidgets.QHBoxLayout()
        fmt_layout.addWidget(QtWidgets.QLabel("Page numbers:"))
        self.fmt_combo = QtWidgets.QComboBox()
        self.fmt_combo.addItems(["Simple","1 of N"])
        self.fmt_combo.currentIndexChanged.connect(lambda i: self.on_page_format(self.fmt_combo.currentText()))
        fmt_layout.addWidget(self.fmt_combo)
        layout.addLayout(fmt_layout)
        bg_layout = QtWidgets.QHBoxLayout()
        bg_layout.addWidget(QtWidgets.QLabel("Number bg:"))
        self.bg_combo = QtWidgets.QComboBox()
        self.bg_combo.addItems(["None","White","Black"])
        self.bg_combo.currentIndexChanged.connect(lambda i: self.on_bg_choice(self.bg_combo.currentText()))
        bg_layout.addWidget(self.bg_combo)
        layout.addLayout(bg_layout)
        wm_layout = QtWidgets.QHBoxLayout()
        self.wm_chk = QtWidgets.QCheckBox("Watermark")
        self.wm_chk.toggled.connect(lambda v: setattr(self, 'watermark_enabled', v))
        wm_layout.addWidget(self.wm_chk)
        self.wm_entry = QtWidgets.QLineEdit()
        self.wm_entry.setPlaceholderText("Text or leave blank")
        self.wm_entry.textChanged.connect(lambda t: setattr(self, 'watermark_text', t))
        wm_layout.addWidget(self.wm_entry)
        layout.addLayout(wm_layout)

        # ------------------------------------------------------------------
        # new options: images per page and page number font size
        ipp_layout = QtWidgets.QHBoxLayout()
        ipp_layout.addWidget(QtWidgets.QLabel("Images per page:"))
        self.ipp_combo = QtWidgets.QComboBox()
        self.ipp_combo.addItems(["1","2","4"])
        self.ipp_combo.setCurrentIndex(0)
        self.ipp_combo.currentIndexChanged.connect(lambda i: setattr(self, 'images_per_page', int(self.ipp_combo.currentText())))
        ipp_layout.addWidget(self.ipp_combo)
        layout.addLayout(ipp_layout)

        font_layout = QtWidgets.QHBoxLayout()
        font_layout.addWidget(QtWidgets.QLabel("Page number font size:"))
        self.font_spin = QtWidgets.QSpinBox()
        self.font_spin.setRange(6,72)
        self.font_spin.setValue(self.page_num_font)
        self.font_spin.valueChanged.connect(lambda v: setattr(self, 'page_num_font', v))
        font_layout.addWidget(self.font_spin)
        layout.addLayout(font_layout)

        # border options (step 4)
        bord_layout = QtWidgets.QHBoxLayout()
        self.bord_chk = QtWidgets.QCheckBox("Border")
        self.bord_chk.toggled.connect(self.on_border_toggle)
        bord_layout.addWidget(self.bord_chk)
        bord_layout.addWidget(QtWidgets.QLabel("Width:"))
        self.bord_spin = QtWidgets.QSpinBox()
        self.bord_spin.setRange(1, 50)
        self.bord_spin.setValue(self.border_width)
        self.bord_spin.valueChanged.connect(lambda v: setattr(self, 'border_width', v))
        self.bord_spin.setEnabled(False)
        bord_layout.addWidget(self.bord_spin)
        self.bord_color_btn = QtWidgets.QPushButton("Color")
        self.bord_color_btn.clicked.connect(self.pick_border_color)
        # initial button background to black
        self.bord_color_btn.setStyleSheet("background-color: #000000;")
        self.bord_color_btn.setEnabled(False)
        bord_layout.addWidget(self.bord_color_btn)
        layout.addLayout(bord_layout)

        layout.addStretch()
        self.stack.addWidget(page)

    def create_step5(self):
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        lbl = QtWidgets.QLabel("Step 5 — Auto-fit to A4 & Margins")
        lbl.setFont(QtGui.QFont(None, 16, QtGui.QFont.Weight.Bold))
        layout.addWidget(lbl)
        
        info = QtWidgets.QLabel("Select page size to auto-fit images. Content will be resized to fit the selected paper size.")
        layout.addWidget(info)
        
        size_layout = QtWidgets.QHBoxLayout()
        size_layout.addWidget(QtWidgets.QLabel("Page size (auto-resize):"))
        self.pagesize_combo = QtWidgets.QComboBox()
        self.pagesize_combo.addItems(["A4 (210×297mm - auto-fit)", "Letter (8.5×11in - auto-fit)"])
        self.pagesize_combo.setCurrentIndex(0)  # Default to A4
        self.pagesize_combo.currentIndexChanged.connect(self.on_pagesize_choice)
        size_layout.addWidget(self.pagesize_combo)
        layout.addLayout(size_layout)
        
        margin_h_layout = QtWidgets.QHBoxLayout()
        margin_h_layout.addWidget(QtWidgets.QLabel("Horizontal margin (left/right):"))
        self.margin_h_spin = QtWidgets.QSpinBox()
        self.margin_h_spin.setRange(0, 100)
        self.margin_h_spin.setValue(self.page_margin_horizontal)
        self.margin_h_spin.setSuffix(" pt")
        self.margin_h_spin.valueChanged.connect(lambda v: setattr(self, 'page_margin_horizontal', v))
        margin_h_layout.addWidget(self.margin_h_spin)
        margin_h_layout.addStretch()
        layout.addLayout(margin_h_layout)
        
        margin_v_layout = QtWidgets.QHBoxLayout()
        margin_v_layout.addWidget(QtWidgets.QLabel("Vertical margin (top/bottom):"))
        self.margin_v_spin = QtWidgets.QSpinBox()
        self.margin_v_spin.setRange(0, 100)
        self.margin_v_spin.setValue(self.page_margin_vertical)
        self.margin_v_spin.setSuffix(" pt")
        self.margin_v_spin.valueChanged.connect(lambda v: setattr(self, 'page_margin_vertical', v))
        margin_v_layout.addWidget(self.margin_v_spin)
        margin_v_layout.addStretch()
        layout.addLayout(margin_v_layout)
        
        desc = QtWidgets.QLabel(
            "A4/Letter: automatically scales images to fit the selected paper size with margins.\n\n"
            "Adjust margins to control spacing around images."
        )
        desc.setStyleSheet("color: #888; font-size: 10pt;")
        layout.addWidget(desc)
        
        # Duplex mode checkbox
        duplex_layout = QtWidgets.QHBoxLayout()
        self.duplex_chk = QtWidgets.QCheckBox("Duplex Mode (Two PDFs for double-sided printing)")
        self.duplex_chk.setChecked(self.duplex_mode)
        self.duplex_chk.toggled.connect(lambda v: setattr(self, 'duplex_mode', v))
        duplex_layout.addWidget(self.duplex_chk)
        duplex_layout.addStretch()
        layout.addLayout(duplex_layout)
        
        duplex_info = QtWidgets.QLabel(
            "When enabled: generates TWO PDFs (odd pages + even pages).\n"
            "Print the first PDF, flip the stack, then print the second PDF on the back."
        )
        duplex_info.setStyleSheet("color: #666; font-size: 9pt;")
        layout.addWidget(duplex_info)
        
        gen_btn = QtWidgets.QPushButton("Generate PDF (Auto-fit to Paper)")
        gen_btn.setMinimumHeight(40)
        gen_btn.setFont(QtGui.QFont(None, 11, QtGui.QFont.Weight.Bold))
        gen_btn.clicked.connect(self.generate_pdf)
        layout.addWidget(gen_btn)
        
        layout.addStretch()
        self.stack.addWidget(page)

    def on_pagesize_choice(self, idx):
        # combo now has 0=A4, 1=Letter
        if idx == 0:
            self.page_size = "a4"
        elif idx == 1:
            self.page_size = "letter"

    def get_target_page_size(self, content_w: float, content_h: float) -> tuple[tuple[float, float], float]:
        """
        Return ((page_w, page_h), scale_factor) based on page_size setting.
        content_w, content_h are the natural content dimensions.
        """
        margin_h = self.page_margin_horizontal
        margin_v = self.page_margin_vertical
        if self.page_size == "a4" or self.page_size == "auto":
            # treat auto same as A4 for printing
            page_w, page_h = A4
            usable_w = page_w - 2 * margin_h
            usable_h = page_h - 2 * margin_v
            # scale to fit inside fixed A4 page (prevent upscaling)
            scale = min(usable_w / content_w, usable_h / content_h, 1.0)
            return ((page_w, page_h), scale)
        elif self.page_size == "letter":
            # Letter: 8.5x11 in = 612x792 points
            page_w, page_h = LETTER
            usable_w = page_w - 2 * margin_h
            usable_h = page_h - 2 * margin_v
            scale = min(usable_w / content_w, usable_h / content_h, 1.0)
            return ((page_w, page_h), scale)
        else:  # unreachable
            return ((content_w, content_h), 1.0)

    def on_sort_choice(self, idx):
        choices = ["File Name", "Date Modified", "File Size"]
        vals = ["name", "mtime", "size"]
        if idx < len(vals):
            self.sort_field = vals[idx]

    def on_sort_dir(self, idx):
        self.sort_direction = "ascending" if idx == 0 else "descending"

    def on_page_format(self, text):
        self.page_format = "simple" if text == "Simple" else "full"

    def on_bg_choice(self, text):
        self.page_bg = text.lower()

    def set_dark_mode(self, enabled: bool):
        # toggle fusion + dark/light palette
        if enabled:
            QtWidgets.QApplication.setStyle(QtWidgets.QStyleFactory.create('Fusion'))
            dark = QtGui.QPalette()
            dark.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(53,53,53))
            dark.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor(255,255,255))
            dark.setColor(QtGui.QPalette.ColorRole.Base, QtGui.QColor(35,35,35))
            dark.setColor(QtGui.QPalette.ColorRole.AlternateBase, QtGui.QColor(53,53,53))
            dark.setColor(QtGui.QPalette.ColorRole.ToolTipBase, QtGui.QColor(255,255,255))
            dark.setColor(QtGui.QPalette.ColorRole.ToolTipText, QtGui.QColor(255,255,255))
            dark.setColor(QtGui.QPalette.ColorRole.Text, QtGui.QColor(255,255,255))
            dark.setColor(QtGui.QPalette.ColorRole.Button, QtGui.QColor(53,53,53))
            dark.setColor(QtGui.QPalette.ColorRole.ButtonText, QtGui.QColor(255,255,255))
            dark.setColor(QtGui.QPalette.ColorRole.BrightText, QtGui.QColor(255,0,0))
            dark.setColor(QtGui.QPalette.ColorRole.Highlight, QtGui.QColor(142,45,197))
            dark.setColor(QtGui.QPalette.ColorRole.HighlightedText, QtGui.QColor(255,255,255))
            QtWidgets.QApplication.setPalette(dark)
        else:
            st = QtWidgets.QApplication.style()
            if st is not None:
                QtWidgets.QApplication.setPalette(st.standardPalette())

    def pick_border_color(self):
        # open a QColorDialog and store normalized RGB
        col = QtWidgets.QColorDialog.getColor()
        if col.isValid():
            # update stored color as tuple 0-1
            self.border_color = (col.red()/255.0, col.green()/255.0, col.blue()/255.0)
            # update button stylesheet to show selected color
            self.bord_color_btn.setStyleSheet(f"background-color: {col.name()};")

    def on_border_toggle(self, enabled: bool):
        # toggle internal flag and enable/disable related controls
        self.border_enabled = enabled
        self.bord_spin.setEnabled(enabled)
        self.bord_color_btn.setEnabled(enabled)

    def process_image(self, im: Image.Image) -> Image.Image:
        # similar to tkinter version
        if self.crop_mode == "crop" and self.crop_box is not None:
            if isinstance(self.crop_box, (tuple, list)) and len(self.crop_box) == 4:
                l, u, r, b = self.crop_box
                if r > l and b > u:
                    im = im.crop(self.crop_box)
        if self.resize_mode == "percent":
            try:
                pct = max(1, int(self.pct_entry.text()))
            except Exception:
                pct = 100
            if pct != 100:
                w = max(1, int(round(im.width * (pct/100.0))))
                h = max(1, int(round(im.height * (pct/100.0))))
                im = im.resize((w,h), RESAMPLE_LANCZOS)
        else:
            try:
                w = int(self.width_entry.text())
                h = int(self.height_entry.text())
                if w > 0 and h > 0:
                    im = im.resize((w,h), RESAMPLE_LANCZOS)
            except Exception:
                pass
        if self.color_mode == "invert":
            if im.mode not in ("RGB","L"):
                im = im.convert("RGB")
            im = ImageOps.invert(im.convert("RGB"))
        else:
            if im.mode == "RGBA":
                bg = Image.new("RGB", im.size, (255,255,255))
                bg.paste(im, mask=im.split()[3])
                im = bg
            elif im.mode != "RGB":
                im = im.convert("RGB")
        return im

    def sort_files(self):
        rev = self.sort_direction == "descending"
        if self.sort_field == "name":
            self.file_paths.sort(key=lambda p: os.path.basename(p).lower(), reverse=rev)
        elif self.sort_field == "mtime":
            self.file_paths.sort(key=lambda p: os.path.getmtime(p), reverse=rev)
        elif self.sort_field == "size":
            self.file_paths.sort(key=lambda p: os.path.getsize(p), reverse=rev)

    def generate_pdf(self):
        if not self.file_paths:
            QtWidgets.QMessageBox.warning(self, "No images", "Please add images before exporting.")
            return
        if self.crop_mode=="crop" and not self.crop_box:
            QtWidgets.QMessageBox.warning(self, "Crop not defined",
                "You selected Crop but have not defined an area.\nPlease use Step 1 to draw a rectangle before proceeding.")
            return
        fname, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save PDF as", "", "PDF files (*.pdf)")
        if not fname:
            return
        # remember dir for next time
        self.settings.setValue("lastDir", os.path.dirname(fname))
        self.sort_files()
        
        if self.duplex_mode:
            # Generate two PDFs for duplex printing
            self._generate_duplex_pdfs(fname)
        else:
            # Generate single PDF normally
            self._generate_single_pdf(fname)
    
    def _generate_duplex_pdfs(self, base_fname: str):
        """Generate two PDFs: one with odd pages, one with even pages for duplex printing."""
        # Split filename and extension
        base_path = base_fname.rsplit('.', 1)[0] if '.' in base_fname else base_fname
        odd_fname = base_path + "_odd.pdf"
        even_fname = base_path + "_even.pdf"
        
        try:
            # Pre-process all images once
            all_processed = []
            for p in self.file_paths:
                with Image.open(p) as im:
                    all_processed.append(self.process_image(im.copy()))
            
            per_page = self.images_per_page if getattr(self, 'images_per_page', 1) in (1,2,4) else 1
            groups = [self.file_paths[i:i+per_page] for i in range(0, len(self.file_paths), per_page)]
            total_pages = len(groups)
            
            # Calculate max cell dimensions
            max_cell_w = max(im.width for im in all_processed) if all_processed else 100
            max_cell_h = max(im.height for im in all_processed) if all_processed else 100
            
            # Determine layout grid
            if per_page == 1:
                cols, rows = 1, 1
            elif per_page == 2:
                cols, rows = 2, 1
            else:  # 4
                cols, rows = 2, 2
            
            content_w = max_cell_w * cols
            content_h = max_cell_h * rows
            (page_w, page_h), scale_factor = self.get_target_page_size(content_w, content_h)
            scaled_cell_w = max_cell_w * scale_factor
            scaled_cell_h = max_cell_h * scale_factor
            margin_h = self.page_margin_horizontal
            margin_v = self.page_margin_vertical
            
            # Progress dialog
            progress = QtWidgets.QProgressDialog("Generating Duplex PDFs...", "Cancel", 0, total_pages, self)
            progress.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
            progress.setAutoClose(True)
            progress.setAutoReset(False)
            
            # Collect odd and even page data separately
            odd_pages_data = []
            even_pages_data = []
            
            for page_idx, group in enumerate(groups, start=1):
                if progress.wasCanceled():
                    break
                progress.setValue(page_idx - 1)
                QtWidgets.QApplication.processEvents()
                
                # Get processed images for this page
                start_idx = (page_idx - 1) * per_page
                procs = all_processed[start_idx:start_idx + per_page]
                
                page_data = {
                    'page_idx': page_idx,
                    'procs': procs,
                    'cols': cols,
                    'rows': rows,
                    'total_pages': total_pages
                }
                
                if page_idx % 2 == 1:
                    odd_pages_data.append(page_data)
                else:
                    even_pages_data.append(page_data)
            
            # Generate odd pages PDF
            self._write_pdf_pages(odd_fname, odd_pages_data, page_w, page_h, scale_factor, 
                                 scaled_cell_w, scaled_cell_h, margin_h, margin_v)
            
            # Generate even pages PDF
            self._write_pdf_pages(even_fname, even_pages_data, page_w, page_h, scale_factor,
                                 scaled_cell_w, scaled_cell_h, margin_h, margin_v)
            
            progress.setValue(total_pages)
            QtWidgets.QMessageBox.information(self, "PDFs Generated", 
                f"Two PDFs created for duplex printing:\n\n"
                f"Odd pages: {os.path.basename(odd_fname)}\n"
                f"Even pages: {os.path.basename(even_fname)}\n\n"
                f"Print odd pages first, flip the stack, then print even pages on the back.")
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "Error", f"Failed to generate duplex PDFs:\n{e}")
    
    def _write_pdf_pages(self, fname: str, pages_data: list, page_w: float, page_h: float,
                        scale_factor: float, scaled_cell_w: float, scaled_cell_h: float,
                        margin_h: float, margin_v: float):
        """Write a list of pages to a PDF file."""
        if not pages_data:
            return
        
        c = canvas.Canvas(fname, pagesize=(page_w, page_h))
        
        for page_info in pages_data:
            page_idx = page_info['page_idx']
            procs = page_info['procs']
            cols = page_info['cols']
            rows = page_info['rows']
            total_pages = page_info['total_pages']
            
            # Draw images
            for idx_img, im_proc in enumerate(procs):
                col = idx_img % cols
                row = idx_img // cols
                x = col * scaled_cell_w + margin_h
                y = page_h - (row + 1) * scaled_cell_h - margin_v
                ir = ImageReader(im_proc)
                c.drawImage(ir, x, y, width=im_proc.width * scale_factor, height=im_proc.height * scale_factor)
            
            # Draw border if requested
            if getattr(self, 'border_enabled', False) and getattr(self, 'border_width', 0) > 0:
                c.saveState()
                c.setLineWidth(self.border_width)
                r, g, b = self.border_color
                c.setStrokeColorRGB(r, g, b)
                for idx_img, im_proc in enumerate(procs):
                    col = idx_img % cols
                    row = idx_img // cols
                    x = col * scaled_cell_w + margin_h
                    y = page_h - (row + 1) * scaled_cell_h - margin_v
                    c.rect(x, y, im_proc.width * scale_factor, im_proc.height * scale_factor, stroke=1, fill=0)
                c.restoreState()
            
            # Watermark
            if self.watermark_enabled and self.watermark_text.strip():
                wm = self.watermark_text.strip()
                if "{page}" in wm:
                    wm = wm.replace("{page}", str(page_idx))
                c.saveState()
                c.setFont("Helvetica", 40)
                c.setFillColorRGB(0.8,0.8,0.8)
                c.drawCentredString(page_w/2, page_h/2, wm)
                c.restoreState()
            
            # Page numbering
            c.setFont("Helvetica", self.page_num_font)
            num_margin = 20
            text = f"{page_idx}" if self.page_format=="simple" else f"{page_idx} / {total_pages}"
            tx_width = c.stringWidth(text, "Helvetica", self.page_num_font)
            if self.page_bg in ("white","black"):
                c.saveState()
                if self.page_bg=="white":
                    c.setFillColorRGB(1,1,1)
                    text_col=(0,0,0)
                else:
                    c.setFillColorRGB(0,0,0)
                    text_col=(1,1,1)
                box_w = tx_width+10
                box_h = self.page_num_font + 4
                x = page_w - box_w - num_margin
                y = num_margin/2 - 2
                c.rect(x, y, box_w, box_h, stroke=0, fill=1)
                c.setFillColorRGB(*text_col)
                c.restoreState()
            c.drawString(page_w - tx_width - num_margin, num_margin/2, text)
            c.showPage()
        
        c.save()
    
    def _generate_single_pdf(self, fname: str):
        """Generate a single PDF with all pages in order."""
        try:
            c = None
            # split into pages based on images_per_page
            per_page = self.images_per_page if getattr(self, 'images_per_page', 1) in (1,2,4) else 1
            groups = [self.file_paths[i:i+per_page] for i in range(0, len(self.file_paths), per_page)]
            total_pages = len(groups)
            
            # Pre-process ALL images to find max dimensions (for consistent page sizing)
            all_processed = []
            for p in self.file_paths:
                with Image.open(p) as im:
                    all_processed.append(self.process_image(im.copy()))
            
            # Calculate max cell dimensions across all images
            max_cell_w = max(im.width for im in all_processed) if all_processed else 100
            max_cell_h = max(im.height for im in all_processed) if all_processed else 100
            
            # Determine layout grid based on images_per_page
            if per_page == 1:
                cols, rows = 1, 1
            elif per_page == 2:
                cols, rows = 2, 1
            else:  # 4
                cols, rows = 2, 2
            
            # Calculate content size based on maximum grid
            content_w = max_cell_w * cols
            content_h = max_cell_h * rows
            
            # Calculate page size once (all pages will be same size now)
            (page_w, page_h), scale_factor = self.get_target_page_size(content_w, content_h)
            scaled_cell_w = max_cell_w * scale_factor
            scaled_cell_h = max_cell_h * scale_factor
            margin_h = self.page_margin_horizontal
            margin_v = self.page_margin_vertical
            # progress dialog
            progress = QtWidgets.QProgressDialog("Generating PDF...", "Cancel", 0, total_pages, self)
            progress.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
            progress.setAutoClose(True)
            progress.setAutoReset(False)
            
            for page_idx, group in enumerate(groups, start=1):
                if progress.wasCanceled():
                    break
                progress.setValue(page_idx-1)
                QtWidgets.QApplication.processEvents()
                
                # Get processed images for this page from pre-processed list
                start_idx = (page_idx - 1) * per_page
                procs = all_processed[start_idx:start_idx + per_page]
                
                # Create canvas with consistent page size for all pages
                if c is None:
                    c = canvas.Canvas(fname, pagesize=(page_w, page_h))
                else:
                    c.setPageSize((page_w, page_h))
                # draw each image into its cell with scaling
                for idx_img, im_proc in enumerate(procs):
                    col = idx_img % cols
                    row = idx_img // cols
                    x = col * scaled_cell_w + margin_h
                    y = page_h - (row + 1) * scaled_cell_h - margin_v
                    ir = ImageReader(im_proc)
                    c.drawImage(ir, x, y, width=im_proc.width * scale_factor, height=im_proc.height * scale_factor)
                # draw border if requested
                if getattr(self, 'border_enabled', False) and getattr(self, 'border_width', 0) > 0:
                    c.saveState()
                    c.setLineWidth(self.border_width)
                    # use stored color
                    r, g, b = self.border_color
                    c.setStrokeColorRGB(r, g, b)
                    # draw bounding box around scaled images
                    for idx_img, im_proc in enumerate(procs):
                        col = idx_img % cols
                        row = idx_img // cols
                        x = col * scaled_cell_w + margin_h
                        y = page_h - (row + 1) * scaled_cell_h - margin_v
                        c.rect(x, y, im_proc.width * scale_factor, im_proc.height * scale_factor, stroke=1, fill=0)
                    c.restoreState()
                # watermark centered on entire page
                if self.watermark_enabled and self.watermark_text.strip():
                    wm = self.watermark_text.strip()
                    if "{page}" in wm:
                        wm = wm.replace("{page}", str(page_idx))
                    c.saveState()
                    c.setFont("Helvetica", 40)
                    c.setFillColorRGB(0.8,0.8,0.8)
                    c.drawCentredString(page_w/2, page_h/2, wm)
                    c.restoreState()
                # page numbering
                c.setFont("Helvetica", self.page_num_font)
                num_margin = 20
                text = f"{page_idx}" if self.page_format=="simple" else f"{page_idx} / {total_pages}"
                tx_width = c.stringWidth(text, "Helvetica", self.page_num_font)
                if self.page_bg in ("white","black"):
                    c.saveState()
                    if self.page_bg=="white":
                        c.setFillColorRGB(1,1,1)
                        text_col=(0,0,0)
                    else:
                        c.setFillColorRGB(0,0,0)
                        text_col=(1,1,1)
                    box_w = tx_width+10
                    box_h = self.page_num_font + 4
                    x = page_w - box_w - num_margin
                    y = num_margin/2 - 2
                    c.rect(x, y, box_w, box_h, stroke=0, fill=1)
                    c.setFillColorRGB(*text_col)
                    c.restoreState()
                c.drawString(page_w - tx_width - num_margin, num_margin/2, text)
                c.showPage()
                # increment progress bar for completed page
                progress.setValue(page_idx)
            if c:
                c.save()
            # ensure dialog finished
            progress.setValue(total_pages)
            QtWidgets.QMessageBox.information(self, "PDF Generated", f"Saved to: {fname}")
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, "Error", f"Failed to generate PDF:\n{e}")

    def closeEvent(self, event):
        # save geometry and preferences
        self.settings.setValue("windowGeometry", self.saveGeometry())
        self.settings.setValue("darkMode", self.dark_action.isChecked())
        super().closeEvent(event)


if __name__ == "__main__":
    app = QtWidgets.QApplication(sys.argv)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
