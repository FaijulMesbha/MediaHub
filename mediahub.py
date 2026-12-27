#!/usr/bin/env python3
"""MediaHub - local video library that plays/resumes through Celluloid (mpv)."""
import hashlib
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

APP_NAME = "MediaHub"
HOME = os.path.expanduser("~")
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "mediahub")
STATE_DIR = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"), "mediahub")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
STATE_FILE = os.path.join(STATE_DIR, "state.json")
WATCH_LATER = os.path.join(HOME, ".config", "mpv", "watch_later")
DEFAULT_LOCATIONS = ["/mnt/hdd/Content"]
ALL_LOCATIONS = "All locations"

VIDEO_EXTS = {
    ".mp4", ".mkv", ".avi", ".webm", ".mov", ".m4v", ".wmv", ".flv", ".ts",
    ".m2ts", ".mpg", ".mpeg", ".3gp", ".ogv", ".rmvb", ".vob", ".divx",
}
SKIP_DIRS = {".", "..", "system volume information", "$recycle.bin", "recycler"}


def natural_key(s):
    return [int(t) if t.isdigit() else t.casefold() for t in re.split(r"(\d+)", s or "")]


def fmt_time(sec):
    sec = int(max(sec or 0, 0))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def human_size(n):
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if abs(n) < 1024 or unit == "TiB":
            return f"{int(n)} B" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} TiB"


def load_config():
    try:
        data = json.loads(Path(CONFIG_FILE).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            locs = data.get("locations")
            if isinstance(locs, list):
                data["locations"] = [os.path.expanduser(str(x)) for x in locs if str(x).strip()]
            return data
    except Exception:
        pass
    return {}


def save_config(cfg):
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        Path(CONFIG_FILE).write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except OSError:
        pass


def load_state():
    try:
        data = json.loads(Path(STATE_FILE).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"last": "", "recent": []}


def save_state(state):
    try:
        os.makedirs(STATE_DIR, exist_ok=True)
        tmp = STATE_FILE + ".tmp"
        Path(tmp).write_text(json.dumps(state, indent=2), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except OSError:
        pass


def watch_hash(path):
    return hashlib.md5(os.fsencode(path)).hexdigest().upper()


def watch_file_path(path, watch_dir=None):
    watch_dir = watch_dir or WATCH_LATER
    return os.path.join(watch_dir, watch_hash(path))


def read_watch_start(path, watch_dir=None):
    hp = watch_file_path(path, watch_dir)
    try:
        with open(hp, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("start="):
                    try:
                        return float(line.split("=", 1)[1])
                    except ValueError:
                        return None
    except OSError:
        pass
    return None


def watch_file_mtime(path, watch_dir=None):
    try:
        return os.path.getmtime(watch_file_path(path, watch_dir))
    except OSError:
        return 0.0


def scan_locations(locations):
    videos = []
    missing = []
    seen = set()
    for loc in locations:
        loc = os.path.abspath(os.path.expanduser(loc))
        if not os.path.isdir(loc):
            missing.append(loc)
            continue
        for base, dirs, files in os.walk(loc, followlinks=False):
            dirs[:] = sorted(
                [d for d in dirs if not d.startswith(".") and d.casefold() not in SKIP_DIRS],
                key=natural_key,
            )
            for f in files:
                if f.startswith("."):
                    continue
                if os.path.splitext(f)[1].lower() not in VIDEO_EXTS:
                    continue
                p = os.path.join(base, f)
                if p in seen:
                    continue
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if not os.path.isfile(p) or st.st_size <= 0:
                    continue
                rel = os.path.relpath(p, loc)
                parts = rel.split(os.sep)
                group = os.path.join(loc, parts[0]) if len(parts) > 1 else base
                folder = os.path.dirname(rel)
                videos.append({
                    "path": p,
                    "name": f,
                    "folder": folder if folder else "—",
                    "location": loc,
                    "group": group,
                    "size": st.st_size,
                })
                seen.add(p)
    videos.sort(key=lambda v: (natural_key(v["group"]), natural_key(v["path"])))
    return videos, missing


def build_playlist(videos, selected_path):
    item = None
    for v in videos:
        if v["path"] == selected_path:
            item = v
            break
    if item is None:
        return [selected_path]
    peers = sorted(
        [v for v in videos if v["group"] == item["group"]],
        key=lambda v: natural_key(v["path"]),
    )
    paths = [v["path"] for v in peers]
    if selected_path in paths:
        i = paths.index(selected_path)
        paths = paths[i:] + paths[:i]
    else:
        paths = [selected_path]
    return paths


CELLULOID_BIN = "/usr/sbin/celluloid" if os.path.exists("/usr/sbin/celluloid") else (shutil.which("celluloid") or "celluloid")


def launch_celluloid(paths, from_start=False):
    cmd = [CELLULOID_BIN, "--new-window"]
    if from_start:
        cmd += ["--mpv-resume-playback=no", "--mpv-start=0"]
    cmd += list(paths)
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def run_selftest():
    import tempfile
    assert natural_key("S02E2") < natural_key("S02E10")
    assert watch_hash("/tmp/resC.mp4") == "0E312AEE5776F1EEC89E0E09D4A4605C"
    with tempfile.TemporaryDirectory(prefix="mediahub-test-") as d:
        vids = os.path.join(d, "lib")
        os.makedirs(os.path.join(vids, "Show", "Season 2"))
        os.makedirs(os.path.join(vids, "Show", "Season 10"))
        for rel in ("Movie/a.mp4", "Show/Season 2/S02E2.mkv", "Show/Season 2/S02E10.mkv",
                    "Show/Season 10/S10E1.mkv", "Show/note.txt"):
            p = os.path.join(vids, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "wb") as f:
                f.write(b"x" * 16)
        videos, missing = scan_locations([vids])
        assert not missing and len(videos) == 4, (len(videos), missing)
        show = [v for v in videos if "Season" in v["path"]]
        assert len(show) == 3
        ep_paths = sorted([v["path"] for v in show], key=lambda p: natural_key(p))
        sel = os.path.join(vids, "Show", "Season 2", "S02E10.mkv")
        pl = build_playlist(videos, sel)
        assert pl[0] == sel and len(pl) == 3, pl
        assert pl[1] == ep_paths[2], pl
        wd = os.path.join(d, "wl")
        os.makedirs(wd)
        with open(os.path.join(wd, watch_hash(sel)), "w") as f:
            f.write("start=12.500000\n")
        assert abs(read_watch_start(sel, wd) - 12.5) < 0.01
    print("SELFTEST OK")


def run_gui():
    import tkinter as tk
    import tkinter.font as tkfont
    from tkinter import ttk, filedialog, messagebox

    BG = "#1e1e1e"
    PANEL = "#242424"
    HEADER = "#303030"
    TEXT = "#ffffff"
    MUTED = "#b5b5b5"
    ACCENT = "#3584e4"
    BORDER = "#3d3d3d"
    CARD_BG = "#2a2a2a"

    def iid_for(key):
        return hashlib.md5(key.encode("utf-8", "surrogateescape")).hexdigest()

    class App(tk.Tk):
        def __init__(self):
            super().__init__(className="mediahub")
            self.title("Celluloid Library")
            self.geometry("1120x700")
            self.minsize(940, 540)
            self.configure(bg=BG)
            cfg = load_config()
            locs = cfg.get("locations")
            if not locs:
                locs = [p for p in DEFAULT_LOCATIONS if os.path.isdir(p)]
            self.locations = locs
            self.state = load_state()
            self.videos = []
            self._visible_videos = []
            self.by_path = {}
            self.positions = {}
            self._nodes = {}
            self._expanded = set()
            self._scanning = False
            self._scan_queue = queue.Queue()
            self._watch_sig = None
            self._card_rows = []
            self.search_var = tk.StringVar(value="")
            self.loc_var = tk.StringVar(value=ALL_LOCATIONS)
            self.status_var = tk.StringVar(value="")
            self._build()
            self.after(120, self.start_scan)
            self.after(2000, self._poll_watch_updates)

        # ---------- UI ----------
        def _build(self):
            try:
                style = ttk.Style(self)
                style.theme_use("clam")
                style.configure(
                    ".", background=BG, foreground=TEXT, fieldbackground=PANEL,
                    bordercolor=BORDER, darkcolor=PANEL, lightcolor=PANEL,
                    troughcolor=PANEL, focuscolor=ACCENT, selectbackground=ACCENT,
                    selectforeground="#ffffff", font=("Sans", 10),
                )
                style.configure("TFrame", background=BG)
                style.configure("TLabel", background=BG, foreground=TEXT)
                style.configure("TButton", background="#333333", foreground=TEXT,
                                bordercolor=BORDER, relief="flat", padding=(10, 5), focuscolor=BG)
                style.map("TButton",
                          background=[("active", "#444444"), ("pressed", "#555555"), ("disabled", "#2a2a2a")],
                          foreground=[("disabled", "#777777")],
                          bordercolor=[("active", "#555555")])
                style.configure("Continue.TButton", background=ACCENT, foreground="#ffffff",
                                bordercolor=ACCENT, font=("Sans", 9, "bold"), padding=(8, 2))
                style.map("Continue.TButton",
                          background=[("active", "#4a90e2"), ("pressed", "#2b6cb8"), ("disabled", "#333333")],
                          foreground=[("disabled", "#777777")],
                          bordercolor=[("active", "#4a90e2"), ("disabled", BORDER)])
                style.configure("Compact.TButton", background="#333333", foreground=TEXT,
                                bordercolor=BORDER, relief="flat", padding=(6, 2), font=("Sans", 8))
                style.map("Compact.TButton",
                          background=[("active", "#444444"), ("pressed", "#555555"), ("disabled", "#2a2a2a")],
                          foreground=[("disabled", "#777777")],
                          bordercolor=[("active", "#555555")])
                style.configure("Icon.TButton", background="#333333", foreground=TEXT,
                                bordercolor=BORDER, relief="flat", padding=(2, 2), font=("Sans", 9))
                style.map("Icon.TButton",
                          background=[("active", "#444444"), ("pressed", "#555555"), ("disabled", "#2a2a2a")],
                          foreground=[("disabled", "#777777")],
                          bordercolor=[("active", "#555555")])
                style.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                                foreground=TEXT, rowheight=28, borderwidth=0,
                                bordercolor=BORDER, font=("Sans", 10))
                style.map("Treeview", background=[("selected", ACCENT)], foreground=[("selected", "#ffffff")])
                style.configure("Treeview.Heading", background=HEADER, foreground="#e6e6e6",
                                relief="flat", padding=(8, 6), font=("Sans", 10, "bold"),
                                bordercolor=BORDER)
                style.map("Treeview.Heading", background=[("active", "#3d3d3d")])
                style.configure("TEntry", fieldbackground="#2a2a2a", foreground=TEXT,
                                insertcolor=TEXT, bordercolor=BORDER, lightcolor=BORDER,
                                darkcolor=BORDER, padding=4)
                style.map("TEntry", fieldbackground=[("focus", "#303030")],
                          bordercolor=[("focus", ACCENT)])
                style.configure("TCombobox", fieldbackground="#2a2a2a", background="#333333",
                                foreground=TEXT, arrowcolor=TEXT, bordercolor=BORDER,
                                lightcolor=BORDER, darkcolor=BORDER, padding=4)
                style.map("TCombobox",
                          fieldbackground=[("readonly", "#2a2a2a"), ("focus", "#303030")],
                          foreground=[("readonly", TEXT)],
                          selectbackground=[("readonly", "#2a2a2a")],
                          selectforeground=[("readonly", TEXT)],
                          bordercolor=[("focus", ACCENT)])
                style.configure("Vertical.TScrollbar", background="#3a3a3a", troughcolor=PANEL,
                                bordercolor=BG, arrowcolor=TEXT, lightcolor="#3a3a3a", darkcolor="#3a3a3a")
                style.configure("Horizontal.TScrollbar", background="#3a3a3a", troughcolor=PANEL,
                                bordercolor=BG, arrowcolor=TEXT, lightcolor="#3a3a3a", darkcolor="#3a3a3a")
                style.map("Vertical.TScrollbar", background=[("active", "#555555")])
                style.map("Horizontal.TScrollbar", background=[("active", "#555555")])
                self.option_add("*TCombobox*Listbox.background", "#2a2a2a")
                self.option_add("*TCombobox*Listbox.foreground", TEXT)
                self.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
                self.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
            except tk.TclError:
                pass

            # Continue-watching cards holder: scrollable canvas + inner frame, capped at 5 rows
            self.cards_holder = tk.Frame(self, bg=BG)
            self.cards_canvas = tk.Canvas(self.cards_holder, bg=BG, highlightthickness=0)
            self.cards_frame = tk.Frame(self.cards_canvas, bg=BG)
            self._cards_window = self.cards_canvas.create_window((0, 0), window=self.cards_frame, anchor="nw")
            self.cards_scrollbar = ttk.Scrollbar(self.cards_holder, orient="vertical",
                                                style="Vertical.TScrollbar",
                                                command=self.cards_canvas.yview)
            self.cards_canvas.configure(yscrollcommand=self.cards_scrollbar.set)
            self.cards_canvas.grid(row=0, column=0, sticky="nsew")
            self.cards_scrollbar.grid(row=0, column=1, sticky="ns")
            self.cards_holder.columnconfigure(0, weight=1)
            self.cards_frame.bind("<Configure>", lambda e: self.cards_canvas.configure(scrollregion=self.cards_canvas.bbox("all")))
            self.cards_canvas.bind("<Configure>", lambda e: (
                self.cards_canvas.itemconfigure(self._cards_window, width=e.width),
                self._fit_cards()))
            self.cards_holder.bind("<Enter>", lambda e: self._bind_card_wheel())
            self.cards_holder.bind("<Leave>", lambda e: self._unbind_card_wheel())
            self.cards_canvas.bind("<Enter>", lambda e: self._bind_card_wheel())
            self.cards_canvas.bind("<Leave>", lambda e: self._unbind_card_wheel())

            bar = ttk.Frame(self, padding=(12, 8, 12, 4))
            bar.pack(fill="x")
            self.toolbar = bar
            ttk.Label(bar, text="Location:").pack(side="left")
            self.loc_box = ttk.Combobox(bar, textvariable=self.loc_var, state="readonly", width=38)
            self.loc_box.pack(side="left", padx=(6, 6))
            self.loc_box.bind("<<ComboboxSelected>>", lambda e: self.refresh_tree())
            ttk.Button(bar, text="Add Folder…", command=self.add_location).pack(side="left")
            ttk.Button(bar, text="Remove Folder", command=self.remove_location).pack(side="left", padx=(4, 0))
            ttk.Button(bar, text="Refresh", command=self.start_scan).pack(side="left", padx=(8, 0))
            ttk.Button(bar, text="⤨ Shuffle All", command=self.shuffle_all).pack(side="left", padx=(6, 0))
            ttk.Label(bar, text="Search:").pack(side="left", padx=(16, 0))
            self.search_entry = ttk.Entry(bar, textvariable=self.search_var, width=26)
            self.search_entry.pack(side="left", padx=(6, 0), fill="x", expand=True)
            self.search_entry.bind("<KeyRelease>", lambda e: self.refresh_tree())

            mid = ttk.Frame(self, padding=(12, 4, 12, 4))
            mid.pack(fill="both", expand=True)
            self.tree = ttk.Treeview(mid, columns=("size", "progress", "shuffle"), show="tree headings",
                                     selectmode="browse")
            self.tree.heading("#0", text="Folder / Video", anchor="w")
            self.tree.heading("size", text="Size")
            self.tree.heading("progress", text="Resume / Videos")
            self.tree.heading("shuffle", text="Shuffle")
            self.tree.column("#0", width=610, anchor="w", stretch=True)
            self.tree.column("size", width=105, anchor="e", stretch=False)
            self.tree.column("progress", width=135, anchor="center", stretch=False)
            self.tree.column("shuffle", width=90, anchor="center", stretch=False)
            self.tree.tag_configure("last", background="#1f3a5f", foreground="#ffffff")
            ysb = ttk.Scrollbar(mid, orient="vertical", command=self.tree.yview)
            xsb = ttk.Scrollbar(mid, orient="horizontal", command=self.tree.xview)
            self.tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)
            self.tree.grid(row=0, column=0, sticky="nsew")
            ysb.grid(row=0, column=1, sticky="ns")
            xsb.grid(row=1, column=0, sticky="ew")
            mid.rowconfigure(0, weight=1)
            mid.columnconfigure(0, weight=1)
            self.tree.bind("<Double-1>", self._on_double)
            self.tree.bind("<Button-1>", self._on_click)
            self.tree.bind("<Motion>", self._on_motion)
            self.tree.bind("<Return>", self._on_activate)
            self.tree.bind("<Button-3>", self._on_context)
            self.tree.bind("<<TreeviewOpen>>", self._on_tree_open)
            self.tree.bind("<<TreeviewClose>>", self._on_tree_close)
            self.menu = tk.Menu(self, tearoff=0, bg="#2d2d2d", fg="#ffffff",
                                activebackground=ACCENT, activeforeground="#ffffff",
                                disabledforeground="#777777", bd=0)
            self.menu.add_command(label="▶ Play / Resume", command=lambda: self.play_selected(False))
            self.menu.add_command(label="▶ Play from start", command=lambda: self.play_selected(True))

            bottom = ttk.Frame(self, padding=(12, 4, 12, 8))
            bottom.pack(fill="x")
            ttk.Button(bottom, text="▶ Play / Resume", command=lambda: self.play_selected(False)).pack(side="left")
            ttk.Button(bottom, text="▶ Play from start", command=lambda: self.play_selected(True)).pack(side="left", padx=(6, 0))
            ttk.Label(bottom, textvariable=self.status_var, anchor="e").pack(side="right", fill="x", expand=True)

        def _update_location_box(self):
            vals = [ALL_LOCATIONS] + self.locations
            self.loc_box.configure(values=vals)
            if self.loc_var.get() not in vals:
                self.loc_var.set(ALL_LOCATIONS)

        # ---------- locations ----------
        def add_location(self):
            init = self.locations[0] if self.locations else HOME
            p = filedialog.askdirectory(title="Add media folder", initialdir=init, mustexist=True)
            if not p:
                return
            p = os.path.abspath(p)
            if p in self.locations:
                messagebox.showinfo(APP_NAME, "That folder is already in the list.")
                return
            self.locations.append(p)
            save_config({"locations": self.locations})
            self._update_location_box()
            self.start_scan()

        def remove_location(self):
            cur = self.loc_var.get()
            if cur == ALL_LOCATIONS:
                messagebox.showinfo(APP_NAME, "Pick the specific folder in the Location list first, then Remove Folder.")
                return
            if cur in self.locations:
                self.locations.remove(cur)
                save_config({"locations": self.locations})
                self._update_location_box()
                self.start_scan()

        # ---------- scanning ----------
        def start_scan(self):
            if self._scanning:
                return
            if not self.locations:
                self.videos = []
                self.by_path = {}
                self.positions = {}
                self.refresh_tree()
                self._update_continue()
                self.status_var.set("No folders selected — click Add Folder…")
                return
            self._scanning = True
            locs = list(self.locations)
            self.status_var.set("Scanning…")
            threading.Thread(target=self._scan_worker, args=(locs,), daemon=True).start()
            self.after(100, self._poll_scan)

        def _scan_worker(self, locs):
            try:
                videos, missing = scan_locations(locs)
                self._scan_queue.put(("ok", videos, missing))
            except Exception as e:
                self._scan_queue.put(("err", str(e), []))

        def _poll_scan(self):
            try:
                kind, payload, missing = self._scan_queue.get_nowait()
            except queue.Empty:
                self.after(100, self._poll_scan)
                return
            self._scanning = False
            if kind == "ok":
                self.videos = payload
                self.by_path = {v["path"]: v for v in payload}
                self.refresh_positions()
                self._update_location_box()
                self.refresh_tree()
                self._update_continue()
                total = sum(v["size"] for v in self.videos)
                msg = f"{len(self.videos)} videos • {human_size(total)}"
                if missing:
                    msg += f" • missing: {', '.join(missing)}"
                self.status_var.set(msg)
            else:
                self.status_var.set(f"Scan failed: {payload}")
                messagebox.showerror(APP_NAME, f"Scan failed:\n{payload}")

        # ---------- resume state ----------
        def _last_path(self):
            lp = self.state.get("last") or ""
            return lp if lp in self.by_path else ""

        def refresh_positions(self):
            pos = {}
            newest_path = None
            newest_m = 0.0
            for v in self.videos:
                p = v["path"]
                s = read_watch_start(p)
                if s is not None and s >= 1:
                    pos[p] = s
                m = watch_file_mtime(p)
                if m > newest_m and s is not None and s >= 1:
                    newest_m = m
                    newest_path = p
            self.positions = pos
            if not self._last_path() and newest_path:
                self.state["last"] = newest_path
                save_state(self.state)

        def _watch_signature(self):
            count = 0
            total = 0.0
            for v in self.videos:
                m = watch_file_mtime(v["path"])
                if m:
                    count += 1
                    total += m
            return (count, round(total, 3))

        def _poll_watch_updates(self):
            try:
                if self.videos:
                    sig = self._watch_signature()
                    if sig != self._watch_sig:
                        self._watch_sig = sig
                        before = self.positions
                        self.refresh_positions()
                        if self.positions != before or self._last_path():
                            self.refresh_tree()
                            self._update_continue()
            finally:
                self.after(2000, self._poll_watch_updates)

        def _folder_display(self, path):
            v = self.by_path.get(path)
            if not v:
                return ""
            rel = os.path.dirname(os.path.relpath(path, v["location"]))
            return rel if rel else os.path.basename(v["location"])

        def _active_cards(self):
            latest = {}  # group folder -> (watch mtime, video path)
            for v in self.videos:
                p = v["path"]
                if p not in self.positions:
                    continue
                m = watch_file_mtime(p)
                g = v["group"]
                if g not in latest or m > latest[g][0]:
                    latest[g] = (m, p)
            return sorted(latest.items(), key=lambda kv: kv[1][0], reverse=True)

        def _update_continue(self):
            for w in self.cards_frame.winfo_children():
                w.destroy()
            self._card_rows = []
            active = self._active_cards() if self.videos else []
            if not active:
                self.cards_holder.pack_forget()
                return
            title_font = ("Sans", 9, "bold")
            meta_font = ("Sans", 8)
            title_measure = tkfont.Font(font=title_font)
            meta_measure = tkfont.Font(font=meta_font)
            for group, (mtime, path) in active:
                v = self.by_path.get(path)
                if not v:
                    continue
                pos = self.positions.get(path)
                where = f"resume at {fmt_time(pos)}" if pos else "not started"
                size_text = human_size(v["size"])
                card = tk.Frame(self.cards_frame, bg=CARD_BG,
                                highlightbackground=ACCENT, highlightthickness=1)
                card.pack(fill="x", pady=(0, 3))
                left = tk.Frame(card, bg=CARD_BG)
                left.pack(side="left", fill="x", expand=True, padx=8, pady=2)
                title_label = tk.Label(left, text=v["name"], fg=TEXT, bg=CARD_BG,
                                       font=title_font, anchor="w")
                title_label.pack(side="left")
                resume_label = tk.Label(left, text=where, fg=MUTED, bg=CARD_BG,
                                        font=meta_font, anchor="w")
                resume_label.pack(side="left", padx=(10, 0))
                size_label = tk.Label(left, text=size_text, fg=MUTED, bg=CARD_BG,
                                      font=meta_font, anchor="w")
                right = tk.Frame(card, bg=CARD_BG)
                right.pack(side="right", padx=8, pady=2)
                ttk.Button(right, text="▶", style="Continue.TButton", width=10,
                           command=lambda p=path: self.play_path(p, False)).pack(side="left")
                ttk.Button(right, text="⏮", style="Icon.TButton", width=2,
                           command=lambda p=path: self.play_path(p, True)).pack(side="left", padx=(6, 0))
                ttk.Button(right, text="✕", style="Icon.TButton", width=2,
                           command=lambda p=path, wf=watch_file_path(path): self._dismiss_card(p, wf)).pack(
                    side="left", padx=(6, 0))
                self._card_rows.append({"card": card, "title_label": title_label,
                                        "resume_label": resume_label, "size_label": size_label,
                                        "right": right, "title_measure": title_measure,
                                        "meta_measure": meta_measure})
            self.cards_holder.pack(fill="x", padx=12, pady=(10, 4), before=self.toolbar)
            n = len(self._card_rows)
            if n > 5:
                self.cards_scrollbar.grid()
            else:
                self.cards_scrollbar.grid_remove()
            self.cards_frame.update_idletasks()
            row_h = (self._card_rows[0]["card"].winfo_reqheight() + 3) if self._card_rows else 0
            self.cards_canvas.configure(height=row_h * min(n, 5))
            self.cards_holder.update_idletasks()
            self._fit_cards()

        def _bind_card_wheel(self):
            self.bind_all("<Button-4>", self._card_wheel_up)
            self.bind_all("<Button-5>", self._card_wheel_down)
            self.bind_all("<MouseWheel>", self._card_wheel_mouse)

        def _unbind_card_wheel(self):
            for seq in ("<Button-4>", "<Button-5>", "<MouseWheel>"):
                self.unbind_all(seq)

        def _card_wheel_up(self, event):
            if event.delta > 0:
                self.cards_canvas.yview_scroll(-1, "units")

        def _card_wheel_down(self, event):
            if event.delta < 0:
                self.cards_canvas.yview_scroll(1, "units")

        def _card_wheel_mouse(self, event):
            if event.delta > 0:
                self.cards_canvas.yview_scroll(-1, "units")
            elif event.delta < 0:
                self.cards_canvas.yview_scroll(1, "units")

        def _fit_cards(self):
            for row in getattr(self, "_card_rows", []):
                try:
                    available = self.cards_canvas.winfo_width()
                except tk.TclError:
                    available = 0
                if available <= 1:
                    available = self.winfo_width() - 24
                if available <= 1:
                    return
                right_w = row["right"].winfo_reqwidth() + 16
                left_avail = available - right_w - 16
                title_w = row["title_measure"].measure(row["title_label"].cget("text"))
                resume_w = row["meta_measure"].measure(row["resume_label"].cget("text"))
                size_w = row["meta_measure"].measure(row["size_label"].cget("text"))
                needed = title_w + resume_w + size_w + 20
                if needed > left_avail:
                    row["size_label"].pack_forget()
                else:
                    row["size_label"].pack(side="left", padx=(10, 0))

        def _dismiss_card(self, path, watch_file):
            try:
                os.remove(watch_file)
            except OSError:
                pass
            self.positions.pop(path, None)
            recent = [p for p in (self.state.get("recent") or []) if p != path]
            self.state["recent"] = recent
            if self.state.get("last") == path:
                self.state["last"] = ""
            save_state(self.state)
            self._update_continue()

        # ---------- tree ----------
        def _selected_node(self):
            sel = self.tree.selection()
            if not sel:
                return None
            return self._nodes.get(sel[0])

        def _selected_path(self):
            node = self._selected_node()
            if node and node.get("type") == "video":
                return node.get("path", "")
            return ""

        def refresh_tree(self, select_path=""):
            if not select_path:
                select_path = self._selected_path()
            q = self.search_var.get().strip().casefold()
            searching = bool(q)
            loc_filter = self.loc_var.get()
            matching = []
            for v in self.videos:
                if loc_filter != ALL_LOCATIONS and v["location"] != loc_filter:
                    continue
                if q and q not in (v["name"] + " " + v["folder"]).casefold():
                    continue
                matching.append(v)

            # Build folder hierarchy from matching videos.
            folders = {}  # abspath -> {"subdirs": set, "videos": list, "size": int, "count": int}

            def ensure(d):
                if d not in folders:
                    folders[d] = {"subdirs": set(), "videos": [], "size": 0, "count": 0}
                return folders[d]

            roots = set()
            for v in matching:
                g = os.path.abspath(v["group"])
                d = os.path.dirname(os.path.abspath(v["path"]))
                chain = []
                cur = d
                while True:
                    chain.append(cur)
                    if cur == g or cur == os.path.dirname(cur):
                        break
                    cur = os.path.dirname(cur)
                chain.reverse()
                for i, fpath in enumerate(chain):
                    fd = ensure(fpath)
                    if i > 0:
                        ensure(chain[i - 1])["subdirs"].add(fpath)
                    fd["size"] += v["size"]
                    fd["count"] += 1
                ensure(d)["videos"].append(v)
                roots.add(chain[0])

            last = self._last_path()
            self.tree.delete(*self.tree.get_children())
            self._nodes = {}
            self._visible_videos = [v["path"] for v in matching]
            select_iid = None
            seen_open = set()

            def insert_folder(folder, parent=""):
                nonlocal select_iid
                fd = folders[folder]
                iid = iid_for("f:" + folder)
                node = {"type": "folder", "path": folder, "videos": []}
                self._nodes[iid] = node
                name = os.path.basename(folder.rstrip(os.sep)) or folder
                is_open = True if searching else (folder in self._expanded)
                if is_open:
                    seen_open.add(folder)
                n = fd["count"]
                self.tree.insert(parent, "end", iid=iid, text=name, open=is_open,
                                 values=(human_size(fd["size"]),
                                         f"{n} video" if n == 1 else f"{n} videos", "Shuffle"))
                subtree = []
                for sub in sorted(fd["subdirs"], key=natural_key):
                    subtree.extend(insert_folder(sub, iid))
                for v in sorted(fd["videos"], key=lambda x: natural_key(x["name"])):
                    viid = iid_for("v:" + v["path"])
                    self._nodes[viid] = {"type": "video", "path": v["path"]}
                    pos = self.positions.get(v["path"])
                    res = fmt_time(pos) if pos else "—"
                    tags = ("last",) if v["path"] == last else ()
                    self.tree.insert(iid, "end", iid=viid, text=v["name"],
                                     values=(human_size(v["size"]), res, ""), tags=tags)
                    subtree.append(v["path"])
                    if v["path"] == select_path:
                        select_iid = viid
                node["videos"] = subtree
                return subtree

            for root in sorted(roots, key=natural_key):
                insert_folder(root)
            self._search_expanded = seen_open if searching else set()
            if select_iid:
                self.tree.selection_set(select_iid)
                self.tree.focus(select_iid)
                self.tree.see(select_iid)

        def _on_tree_open(self, event=None):
            node = self._nodes.get(self.tree.focus())
            if node and node.get("type") == "folder":
                self._expanded.add(node["path"])

        def _on_tree_close(self, event=None):
            node = self._nodes.get(self.tree.focus())
            if node and node.get("type") == "folder":
                self._expanded.discard(node["path"])

        def _toggle_folder(self, iid):
            node = self._nodes.get(iid)
            if not node or node.get("type") != "folder":
                return
            is_open = bool(self.tree.item(iid, "open"))
            self.tree.item(iid, open=not is_open)
            if is_open:
                self._expanded.discard(node["path"])
            else:
                self._expanded.add(node["path"])

        # ---------- playback ----------
        def _shuffle_cell(self, event):
            iid = self.tree.identify_row(event.y)
            col = self.tree.identify_column(event.x)
            node = self._nodes.get(iid) if iid else None
            if node and node.get("type") == "folder" and col == "#3":
                return iid, node
            return None, None

        def _on_click(self, event):
            iid, node = self._shuffle_cell(event)
            if iid:
                self.tree.selection_set(iid)
                self.shuffle_folder(node)
                return "break"

        def _on_motion(self, event):
            iid, node = self._shuffle_cell(event)
            self.tree.configure(cursor="hand2" if iid else "")

        def shuffle_folder(self, node):
            pool = node.get("videos") or []
            if not pool:
                messagebox.showinfo(APP_NAME, "No videos in this folder.")
                return
            self.play_path(random.choice(pool), from_start=False)

        def shuffle_all(self):
            pool = self._visible_videos or []
            if not pool:
                messagebox.showinfo(APP_NAME, "No videos to shuffle.")
                return
            self.play_path(random.choice(pool), from_start=False)

        def _on_double(self, event):
            iid, node = self._shuffle_cell(event)
            if iid:
                return
            iid = self.tree.identify_row(event.y)
            if not iid:
                return
            node = self._nodes.get(iid)
            if not node:
                return
            if node.get("type") == "folder":
                self._toggle_folder(iid)
            else:
                self.tree.selection_set(iid)
                self.play_path(node["path"], from_start=False)

        def _on_activate(self, event=None):
            node = self._selected_node()
            if not node:
                return
            if node.get("type") == "folder":
                sel = self.tree.selection()
                if sel:
                    self._toggle_folder(sel[0])
            else:
                self.play_path(node["path"], from_start=False)

        def _on_context(self, event):
            iid = self.tree.identify_row(event.y)
            if not iid:
                return
            node = self._nodes.get(iid)
            if not node or node.get("type") != "video":
                return
            self.tree.selection_set(iid)
            try:
                self.menu.tk_popup(event.x_root, event.y_root)
            finally:
                self.menu.grab_release()

        def play_last(self, from_start=False):
            lp = self._last_path()
            if lp:
                self.play_path(lp, from_start=from_start)

        def play_selected(self, from_start=False):
            node = self._selected_node()
            if not node:
                messagebox.showinfo(APP_NAME, "Open a folder and select a video first.")
                return
            if node.get("type") == "folder":
                messagebox.showinfo(APP_NAME, "Select a video inside the folder (open it first).")
                return
            self.play_path(node["path"], from_start=from_start)

        def play_path(self, path, from_start=False):
            if not os.path.isfile(path):
                messagebox.showerror(APP_NAME, f"File not found:\n{path}")
                return
            paths = build_playlist(self.videos, path)
            self.state["last"] = path
            recent = [p for p in (self.state.get("recent") or []) if p != path]
            recent.insert(0, path)
            self.state["recent"] = recent[:20]
            save_state(self.state)
            try:
                launch_celluloid(paths, from_start=from_start)
            except Exception as e:
                messagebox.showerror(APP_NAME, f"Could not launch Celluloid:\n{e}")
                return
            self.refresh_tree(select_path=path)
            self._update_continue()
            self.status_var.set(f"Playing {os.path.basename(path)} ({len(paths)} in playlist)")

    App().mainloop()


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        run_selftest()
    else:
        args = [a for a in sys.argv[1:] if not a.startswith("-")]
        files = [os.path.abspath(a) for a in args
                 if os.path.isfile(a) and os.path.splitext(a)[1].lower() in VIDEO_EXTS]
        if files:
            launch_celluloid(files, from_start=False)
        else:
            run_gui()
