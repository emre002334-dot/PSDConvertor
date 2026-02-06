from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional
import threading
import queue

from psd_tools import PSDImage
from PIL import Image


def convert_psd_to_image(psd_path: Path) -> Image.Image:
    """Open PSD and flatten into a single image."""
    psd = PSDImage.open(psd_path)

    # Different psd-tools versions may have different methods
    if hasattr(psd, "composite"):
        img = psd.composite()
    elif hasattr(psd, "as_PIL"):
        img = psd.as_PIL()
    else:
        raise AttributeError("This psd-tools version does not support composite/as_PIL.")

    # Convert to RGB for PDF/JPG
    if img.mode != "RGB":
        img = img.convert("RGB")

    return img


def get_unique_output_path(out_path: Path) -> Path:
    """
    If out_path exists, return a unique path by appending _1, _2, ...
    Example: file.pdf -> file_1.pdf -> file_2.pdf ...
    """
    if not out_path.exists():
        return out_path

    stem = out_path.stem
    suffix = out_path.suffix
    parent = out_path.parent

    i = 1
    while True:
        candidate = parent / f"{stem}_{i}{suffix}"
        if not candidate.exists():
            return candidate
        i += 1


def convert_folder(
    input_folder,
    output_folder,
    fmt,
    quality,
    recursive,
    resize_percent=None,
    dpi_value=72,
    *,
    on_progress: Optional[Callable[[int, int, Path], None]] = None,
    cancel_event: Optional[threading.Event] = None,
):
    """
    Convert all PSD files in a folder to the selected format.

    on_progress(processed, total, current_rel_path) is called after each file.
    cancel_event, if set, will stop the conversion gracefully.
    """
    input_folder = Path(input_folder)
    output_folder = Path(output_folder)

    if not input_folder.is_dir():
        raise FileNotFoundError(f"Input folder not found: {input_folder}")

    output_folder.mkdir(parents=True, exist_ok=True)

    psd_files = list(input_folder.rglob("*.psd")) if recursive else list(input_folder.glob("*.psd"))
    if not psd_files:
        raise RuntimeError("No PSD files found.")

    total = len(psd_files)
    print(f"{total} PSD files found. Starting conversion...\n")

    processed = 0
    for psd_path in psd_files:
        if cancel_event is not None and cancel_event.is_set():
            print("\nConversion cancelled by user.")
            break

        rel_path = psd_path.relative_to(input_folder)
        out_path = (output_folder / rel_path).with_suffix("." + fmt.lower())
        out_path.parent.mkdir(parents=True, exist_ok=True)

        # Avoid overwriting existing files
        out_path = get_unique_output_path(out_path)

        print(f"[{processed+1}/{total}] Processing: {rel_path}")

        try:
            img = convert_psd_to_image(psd_path)

            # Resize if enabled
            if resize_percent is not None:
                factor = float(resize_percent) / 100.0
                new_size = (int(img.width * factor), int(img.height * factor))
                img = img.resize(new_size, Image.LANCZOS)

            # Use fixed DPI
            d = float(dpi_value)

            if fmt == "pdf":
                img.save(out_path, "PDF", resolution=d, dpi=(d, d))
            elif fmt in ("jpg", "jpeg"):
                q = quality if quality is not None else 80
                img.save(out_path, "JPEG", quality=q, dpi=(d, d))
            elif fmt == "png":
                img.save(out_path, "PNG", optimize=True, dpi=(d, d))
            else:
                raise ValueError(f"Unsupported format: {fmt}")

        except Exception as e:
            print(f"!!! ERROR: {rel_path} -> {e}")

        processed += 1
        if on_progress is not None:
            on_progress(processed, total, rel_path)

    if processed == total:
        print("\nProcess completed!")
    print(f"Outputs saved to: {output_folder}")


# ---------------- GUI SECTION ---------------- #


def run_gui():
    import os
    import sys
    import subprocess
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    # Optional drag & drop support
    DND_AVAILABLE = False
    try:
        from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore
        DND_AVAILABLE = True
    except Exception:
        DND_AVAILABLE = False

    def open_folder_in_explorer(folder_path: str):
        """Open a folder in the OS file explorer."""
        if not folder_path:
            return
        p = Path(folder_path)
        if not p.exists():
            return

        try:
            if sys.platform.startswith("win"):
                os.startfile(str(p))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.run(["open", str(p)], check=False)
            else:
                subprocess.run(["xdg-open", str(p)], check=False)
        except Exception:
            pass

    class PSDConverterGUI:
        def __init__(self, root):
            self.root = root
            root.title("PSD Converter - GUI")

            self.cancel_event = threading.Event()
            self.worker_thread: Optional[threading.Thread] = None
            self.ui_queue: "queue.Queue[tuple[str, object]]" = queue.Queue()

            main_frame = ttk.Frame(root, padding=10)
            main_frame.grid(row=0, column=0, sticky="nsew")
            root.columnconfigure(0, weight=1)
            root.rowconfigure(0, weight=1)

            self.build_menu()

            # --- Folder Selection --- #
            ttk.Label(main_frame, text="PSD Folder:").grid(row=0, column=0, sticky="w")
            self.input_var = tk.StringVar()
            self.input_entry = ttk.Entry(main_frame, textvariable=self.input_var, width=50)
            self.input_entry.grid(row=0, column=1, sticky="ew", padx=5)
            ttk.Button(main_frame, text="Browse", command=self.browse_input).grid(row=0, column=2)

            ttk.Label(main_frame, text="Output Folder:").grid(row=1, column=0, sticky="w")
            self.output_var = tk.StringVar()
            self.output_entry = ttk.Entry(main_frame, textvariable=self.output_var, width=50)
            self.output_entry.grid(row=1, column=1, sticky="ew", padx=5)
            ttk.Button(main_frame, text="Browse", command=self.browse_output).grid(row=1, column=2)

            main_frame.columnconfigure(1, weight=1)

            # --- Format Selection --- #
            ttk.Label(main_frame, text="Format:").grid(row=2, column=0, sticky="w", pady=(10, 0))
            self.format_var = tk.StringVar(value="pdf")
            format_frame = ttk.Frame(main_frame)
            format_frame.grid(row=2, column=1, sticky="w", pady=(10, 0))

            ttk.Radiobutton(
                format_frame, text="PDF",
                variable=self.format_var, value="pdf",
                command=self.on_format_change
            ).grid(row=0, column=0, padx=5)

            ttk.Radiobutton(
                format_frame, text="JPG",
                variable=self.format_var, value="jpg",
                command=self.on_format_change
            ).grid(row=0, column=1, padx=5)

            ttk.Radiobutton(
                format_frame, text="PNG",
                variable=self.format_var, value="png",
                command=self.on_format_change
            ).grid(row=0, column=2, padx=5)

            # --- Quality (JPG only) --- #
            ttk.Label(main_frame, text="Quality (JPG):").grid(row=3, column=0, sticky="w")
            self.quality_var = tk.StringVar(value="Medium (80)")
            self.quality_combo = ttk.Combobox(
                main_frame,
                textvariable=self.quality_var,
                state="readonly",
                values=["Minimum (60)", "Medium (80)", "Maximum (95)"],
                width=20,
            )
            self.quality_combo.grid(row=3, column=1, sticky="w", padx=5)
            self.update_quality_state()

            # --- Scan Subfolders --- #
            self.recursive_var = tk.BooleanVar(value=True)
            ttk.Checkbutton(
                main_frame,
                text="Scan subfolders",
                variable=self.recursive_var,
            ).grid(row=4, column=1, sticky="w", pady=(10, 0))

            # --- Resize Option --- #
            resize_frame = ttk.Frame(main_frame)
            resize_frame.grid(row=5, column=0, columnspan=3, sticky="w", pady=(10, 0))

            ttk.Label(resize_frame, text="Resize:").grid(row=0, column=0, padx=(0, 10))
            self.resize_mode = tk.StringVar(value="no")

            ttk.Radiobutton(
                resize_frame, text="No",
                variable=self.resize_mode, value="no",
                command=self.on_resize_radio_change
            ).grid(row=0, column=1)

            ttk.Radiobutton(
                resize_frame, text="Yes",
                variable=self.resize_mode, value="yes",
                command=self.on_resize_radio_change
            ).grid(row=0, column=2, padx=(5, 15))

            self.resize_var = tk.StringVar(value="100")
            self.resize_entry = ttk.Entry(resize_frame, textvariable=self.resize_var, width=6, state="disabled")
            self.resize_entry.grid(row=0, column=3)
            ttk.Label(resize_frame, text="%").grid(row=0, column=4, padx=(3, 0))

            # --- DPI Lock --- #
            dpi_frame = ttk.Frame(main_frame)
            dpi_frame.grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))

            self.dpi_lock_var = tk.BooleanVar(value=True)
            ttk.Checkbutton(
                dpi_frame,
                text="Lock DPI",
                variable=self.dpi_lock_var,
                command=self.on_dpi_lock_change
            ).grid(row=0, column=0, padx=(0, 10))

            ttk.Label(dpi_frame, text="DPI:").grid(row=0, column=1)
            self.dpi_var = tk.StringVar(value="300")
            self.dpi_entry = ttk.Entry(dpi_frame, textvariable=self.dpi_var, width=8)
            self.dpi_entry.grid(row=0, column=2, padx=(5, 0))

            # --- Progress --- #
            progress_frame = ttk.Frame(main_frame)
            progress_frame.grid(row=7, column=0, columnspan=3, sticky="ew", pady=(15, 0))
            progress_frame.columnconfigure(0, weight=1)

            self.progress_var = tk.DoubleVar(value=0.0)
            self.progress = ttk.Progressbar(
                progress_frame,
                mode="determinate",
                variable=self.progress_var,
                maximum=100.0,
            )
            self.progress.grid(row=0, column=0, sticky="ew")

            self.status_var = tk.StringVar(value="Ready.")
            ttk.Label(progress_frame, textvariable=self.status_var, foreground="gray").grid(
                row=1, column=0, sticky="w", pady=(5, 0)
            )

            # --- Buttons (Convert + Cancel) --- #
            btn_frame = ttk.Frame(main_frame)
            btn_frame.grid(row=8, column=0, columnspan=3, pady=(15, 0))

            self.start_button = ttk.Button(btn_frame, text="Convert", command=self.start_conversion)
            self.start_button.grid(row=0, column=0, padx=(0, 10))

            self.cancel_button = ttk.Button(btn_frame, text="Cancel", command=self.cancel_conversion, state="disabled")
            self.cancel_button.grid(row=0, column=1)

            # --- Info Note --- #
            note_text = (
                "Tip: You can drag & drop folders into the input/output fields."
                if DND_AVAILABLE else
                "Tip: Install 'tkinterdnd2' to enable drag & drop (optional)."
            )
            ttk.Label(main_frame, text=note_text, foreground="gray").grid(
                row=9, column=0, columnspan=3, pady=(10, 0)
            )

            if DND_AVAILABLE:
                self.enable_drag_and_drop()

            # Poll UI queue
            self.root.after(100, self.process_ui_queue)

        # ---------------- Menu Bar ---------------- #

        def build_menu(self):
            import tkinter as tk

            menubar = tk.Menu(self.root)

            file_menu = tk.Menu(menubar, tearoff=0)
            file_menu.add_command(label="Select PSD Folder...", command=self.browse_input)
            file_menu.add_command(label="Select Output Folder...", command=self.browse_output)
            file_menu.add_separator()
            file_menu.add_command(label="Open Output Folder", command=self.open_output_folder)
            file_menu.add_separator()
            file_menu.add_command(label="Exit", command=self.root.quit)
            menubar.add_cascade(label="File", menu=file_menu)

            help_menu = tk.Menu(menubar, tearoff=0)
            help_menu.add_command(label="How to Use", command=self.show_how_to_use)
            help_menu.add_command(label="About", command=self.show_about)
            menubar.add_cascade(label="Help", menu=help_menu)

            self.root.config(menu=menubar)

        def show_how_to_use(self):
            msg = (
                "1) Choose a PSD folder and an output folder.\n"
                "2) Select output format (PDF/JPG/PNG).\n"
                "3) Optional: enable Resize and set percentage.\n"
                "4) Optional: Lock DPI and set the DPI value.\n"
                "5) Click Convert.\n\n"
                "Tip: If drag & drop is enabled, you can drop folders into the input/output fields."
            )
            from tkinter import messagebox
            messagebox.showinfo("How to Use", msg)

        def show_about(self):
            msg = (
                "PSD Converter\n"
                "Converts PSD files into PDF/JPG/PNG using psd-tools + Pillow.\n"
                "Adds: Drag&Drop, Menu bar, Progress, Cancel, Output suffix on conflicts.\n\n"
                "Drag & Drop support: tkinterdnd2 (optional)."
            )
            from tkinter import messagebox
            messagebox.showinfo("About", msg)

        def open_output_folder(self):
            open_folder_in_explorer(self.output_var.get().strip().strip('"'))

        # ---------------- Drag & Drop ---------------- #

        def enable_drag_and_drop(self):
            from tkinterdnd2 import DND_FILES  # type: ignore

            self.input_entry.drop_target_register(DND_FILES)
            self.input_entry.dnd_bind("<<Drop>>", self.on_drop_input)

            self.output_entry.drop_target_register(DND_FILES)
            self.output_entry.dnd_bind("<<Drop>>", self.on_drop_output)

        @staticmethod
        def _normalize_drop_path(data: str) -> str:
            """
            Normalize drop data from TkinterDnD.
            - May contain braces: {C:/Path With Spaces}
            - May contain multiple paths; we take the first.
            """
            if not data:
                return ""
            s = data.strip()

            if s.startswith("{"):
                parts = []
                cur = ""
                depth = 0
                for ch in s:
                    if ch == "{":
                        depth += 1
                        if depth == 1:
                            cur = ""
                            continue
                    if ch == "}":
                        depth -= 1
                        if depth == 0:
                            parts.append(cur)
                            cur = ""
                            continue
                    if depth >= 1:
                        cur += ch
                s = parts[0].strip() if parts else s.strip("{}")
            else:
                s = s.split()[0]

            return s.strip().strip('"')

        def on_drop_input(self, event):
            path = self._normalize_drop_path(event.data)
            if not path:
                return
            p = Path(path)
            if p.is_file():
                p = p.parent
            self.input_var.set(str(p))

        def on_drop_output(self, event):
            path = self._normalize_drop_path(event.data)
            if not path:
                return
            p = Path(path)
            if p.is_file():
                p = p.parent
            self.output_var.set(str(p))

        # ---------------- UI / State ---------------- #

        def process_ui_queue(self):
            """Process queued UI updates from the worker thread."""
            try:
                while True:
                    kind, payload = self.ui_queue.get_nowait()

                    if kind == "progress":
                        processed, total, rel_path = payload  # type: ignore[misc]
                        pct = (processed / total) * 100.0 if total else 0.0
                        remaining = total - processed
                        self.progress_var.set(pct)
                        self.status_var.set(
                            f"Processing {processed}/{total} (remaining: {remaining}) — {rel_path}"
                        )

                    elif kind == "done":
                        cancelled = bool(payload)
                        self.start_button.configure(state="normal")
                        self.cancel_button.configure(state="disabled")
                        if cancelled:
                            self.status_var.set("Cancelled.")
                            from tkinter import messagebox
                            messagebox.showinfo("Cancelled", "Conversion was cancelled.")
                        else:
                            self.progress_var.set(100.0)
                            self.status_var.set("Completed.")
                            from tkinter import messagebox
                            messagebox.showinfo("Done", "Conversion completed successfully!")

                    elif kind == "error":
                        err_text = str(payload)
                        self.start_button.configure(state="normal")
                        self.cancel_button.configure(state="disabled")
                        self.status_var.set("Error.")
                        from tkinter import messagebox
                        messagebox.showerror("Error", f"Conversion failed:\n{err_text}")

            except queue.Empty:
                pass

            self.root.after(100, self.process_ui_queue)

        # ---------------- Validation / Helpers ---------------- #

        def browse_input(self):
            folder = filedialog.askdirectory(title="Select PSD folder")
            if folder:
                self.input_var.set(folder)

        def browse_output(self):
            folder = filedialog.askdirectory(title="Select output folder")
            if folder:
                self.output_var.set(folder)

        def on_format_change(self):
            self.update_quality_state()

        def update_quality_state(self):
            fmt = self.format_var.get()
            self.quality_combo.configure(state=("readonly" if fmt == "jpg" else "disabled"))

        def on_resize_radio_change(self):
            self.resize_entry.configure(state=("normal" if self.resize_mode.get() == "yes" else "disabled"))

        def on_dpi_lock_change(self):
            self.dpi_entry.configure(state=("normal" if self.dpi_lock_var.get() else "disabled"))

        def get_quality_value(self):
            if self.format_var.get() != "jpg":
                return None
            text = self.quality_var.get()
            if text.startswith("Minimum"):
                return 60
            if text.startswith("Maximum"):
                return 95
            return 80

        # ---------------- Convert / Cancel ---------------- #

        def start_conversion(self):
            if self.worker_thread and self.worker_thread.is_alive():
                return

            input_path = self.input_var.get().strip().strip('"')
            output_path = self.output_var.get().strip().strip('"')

            if not input_path:
                messagebox.showerror("Error", "Please enter PSD folder path.")
                return
            if not output_path:
                messagebox.showerror("Error", "Please enter output folder path.")
                return

            fmt = self.format_var.get()
            quality = self.get_quality_value()
            recursive = self.recursive_var.get()

            resize_percent = None
            if self.resize_mode.get() == "yes":
                raw = self.resize_var.get().strip()
                if not raw:
                    messagebox.showerror("Error", "Resize percentage cannot be empty.")
                    return
                if not raw.isdigit():
                    messagebox.showerror("Error", "Resize percentage must be numeric.")
                    return
                resize_percent = int(raw)
                if resize_percent <= 0:
                    messagebox.showerror("Error", "Resize percentage must be greater than 0.")
                    return
                if resize_percent > 500:
                    messagebox.showerror("Error", "Values above 500% are not recommended.")
                    return

            if self.dpi_lock_var.get():
                raw_dpi = self.dpi_var.get().strip()
                if not raw_dpi:
                    messagebox.showerror("Error", "DPI value cannot be empty.")
                    return
                if not raw_dpi.isdigit():
                    messagebox.showerror("Error", "DPI value must be numeric.")
                    return
                dpi_value = int(raw_dpi)
                if dpi_value <= 0:
                    messagebox.showerror("Error", "DPI must be greater than 0.")
                    return
            else:
                dpi_value = 72

            # Reset UI state
            self.cancel_event.clear()
            self.progress_var.set(0.0)
            self.status_var.set("Starting...")
            self.start_button.configure(state="disabled")
            self.cancel_button.configure(state="normal")

            def on_progress(processed: int, total: int, rel_path: Path):
                self.ui_queue.put(("progress", (processed, total, rel_path)))

            def worker():
                try:
                    convert_folder(
                        input_folder=input_path,
                        output_folder=output_path,
                        fmt=fmt,
                        quality=quality,
                        recursive=recursive,
                        resize_percent=resize_percent,
                        dpi_value=dpi_value,
                        on_progress=on_progress,
                        cancel_event=self.cancel_event,
                    )
                    cancelled = self.cancel_event.is_set()
                    self.ui_queue.put(("done", cancelled))
                except Exception as e:
                    self.ui_queue.put(("error", str(e)))

            self.worker_thread = threading.Thread(target=worker, daemon=True)
            self.worker_thread.start()

        def cancel_conversion(self):
            self.cancel_event.set()
            self.cancel_button.configure(state="disabled")
            self.status_var.set("Cancelling... (will stop after the current file)")

    # Create root window (DnD-enabled if available)
    if DND_AVAILABLE:
        root = TkinterDnD.Tk()  # type: ignore[name-defined]
    else:
        root = tk.Tk()

    PSDConverterGUI(root)
    root.mainloop()


def main():
    run_gui()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        import traceback
        print("Unexpected error:", e)
        traceback.print_exc()
        input("Press Enter to exit...")
