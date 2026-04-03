"""
Zapret2 GUI Launcher for Windows
Translates proven strategies from zapret-discord-youtube (Flowseal) into zapret2 Lua syntax.
Includes domain lists, autohostlist, and a domain editor.
"""

import subprocess
import threading
import json
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from pathlib import Path

# --- Paths ---

BASE_DIR = Path(__file__).parent
ZAPRET_DIR = BASE_DIR / "zapret2"
LISTS_DIR = BASE_DIR / "lists"
CONFIG_FILE = BASE_DIR / "gui_config.json"

# Search for winws2.exe in multiple locations
_WINWS_CANDIDATES = [
    ZAPRET_DIR / "binaries" / "winws2.exe",
    ZAPRET_DIR / "winws2.exe",
    BASE_DIR / "winws2.exe",
]
WINWS_BIN = next((p for p in _WINWS_CANDIDATES if p.exists()), _WINWS_CANDIDATES[0])

# Autohostlist file — zapret2 writes detected blocked domains here
AUTOHOSTLIST_FILE = LISTS_DIR / "autohostlist.txt"


# --- Domain list helpers ---

def list_path(name):
    return str(LISTS_DIR / name)


def ensure_list_file(name):
    p = LISTS_DIR / name
    if not p.exists():
        p.write_text("", encoding="utf-8")
    return str(p)


# --- Strategy builders ---
# Each strategy returns a list of winws2 CLI args (filter chains separated by --new).
# Modeled after Flowseal/zapret-discord-youtube "general (FAKE TLS AUTO)" adapted to zapret2 Lua syntax.

def _hostlist_args(list_names, exclude=False):
    """Build --hostlist= or --hostlist-exclude= args for given list files."""
    flag = "--hostlist-exclude" if exclude else "--hostlist"
    result = []
    for name in list_names:
        p = LISTS_DIR / name
        if p.exists() and p.stat().st_size > 0:
            result.append(f"{flag}={p}")
    return result


def build_strategy_fake_tls_auto(services, game_ports_tcp="", game_ports_udp=""):
    """
    FAKE TLS AUTO — the strategy that works for YouTube/Steam in Flowseal.
    Translated to zapret2 --lua-desync= syntax.
    """
    # Collect hostlists per service
    svc_lists = []
    for svc in services:
        cfg = SERVICE_PROFILES.get(svc)
        if cfg:
            svc_lists.extend(cfg.get("hostlists", []))
    svc_lists = list(dict.fromkeys(svc_lists))  # deduplicate, preserve order

    # Always include user list and general list
    all_lists = svc_lists + ["list-general.txt", "list-user.txt"]
    all_lists = list(dict.fromkeys(all_lists))
    exclude_lists = ["list-exclude.txt"]

    hl = _hostlist_args(all_lists)
    hl_ex = _hostlist_args(exclude_lists, exclude=True)
    hl_auto = [f"--hostlist-auto={AUTOHOSTLIST_FILE}"]

    # --- WinDivert filter ports ---
    tcp_ports = "80,443"
    udp_ports = "443"

    has_discord = "discord" in services
    has_gaming = "r6siege" in services or "steam" in services

    if has_discord:
        tcp_ports += ",2053,2083,2087,2096,8443"
        udp_ports += ",19294-19344,50000-50100"
    if has_gaming and game_ports_tcp:
        tcp_ports += f",{game_ports_tcp}"
    if has_gaming and game_ports_udp:
        udp_ports += f",{game_ports_udp}"

    args = [
        f"--wf-tcp-out={tcp_ports}",
        f"--wf-udp-out={udp_ports}",
        # Lua init (load antidpi + auto libraries)
        f"--lua-init=@{ZAPRET_DIR / 'lua' / 'zapret-lib.lua'}",
        f"--lua-init=@{ZAPRET_DIR / 'lua' / 'zapret-antidpi.lua'}",
        f"--lua-init=@{ZAPRET_DIR / 'lua' / 'zapret-auto.lua'}",
    ]

    # --- Chain 1: QUIC UDP for hostlisted domains ---
    args += [
        "--filter-udp=443", "--filter-l7=quic", "--payload=quic_initial",
        *hl, *hl_ex, *hl_auto,
        "--lua-desync=fake:blob=fake_default_quic:repeats=11",
    ]

    # --- Chain 2: Discord voice/STUN ---
    if has_discord:
        args += [
            "--new",
            "--filter-udp=19294-19344,50000-50100", "--filter-l7=discord,stun",
            "--lua-desync=fake:blob=fake_default_quic:repeats=6",
        ]

    # --- Chain 3: Discord alt TCP ports (discord.media) ---
    if has_discord:
        args += [
            "--new",
            "--filter-tcp=2053,2083,2087,2096,8443",
            "--hostlist-domains=discord.media",
            "--lua-desync=fake:blob=fake_default_tls:repeats=11:badseq:tls_mod=rnd,dupsid,sni=www.google.com",
            "--lua-desync=multidisorder:pos=1,midsld",
        ]

    # --- Chain 4: YouTube/Google TCP 443 (special: ip_id=zero) ---
    has_youtube = "youtube" in services
    if has_youtube:
        yt_hl = _hostlist_args(["list-youtube.txt"])
        args += [
            "--new",
            "--filter-tcp=443", "--filter-l7=tls", "--payload=tls_client_hello",
            *yt_hl,
            "--lua-desync=fake:blob=fake_default_tls:repeats=11:badseq:ip_id=zero:tls_mod=rnd,dupsid,sni=www.google.com",
            "--lua-desync=multidisorder:pos=1,midsld",
        ]

    # --- Chain 5: General TCP 80,443 with hostlists ---
    args += [
        "--new",
        "--filter-tcp=80,443", "--filter-l7=http,tls",
        *hl, *hl_ex, *hl_auto,
        "--lua-desync=fake:blob=fake_default_tls:repeats=11:badseq:tls_mod=rnd,dupsid,sni=www.google.com",
        "--lua-desync=multidisorder:pos=1,midsld",
    ]

    # --- Chain 6: Game TCP (wide port range) ---
    if has_gaming and game_ports_tcp:
        args += [
            "--new",
            f"--filter-tcp={game_ports_tcp}",
            *hl, *hl_ex,
            "--lua-desync=fake:blob=fake_default_tls:repeats=11:badseq:tls_mod=rnd,dupsid,sni=www.google.com",
            "--lua-desync=multidisorder:pos=1,midsld",
        ]

    # --- Chain 7: Game UDP (wide port range) ---
    if has_gaming and game_ports_udp:
        args += [
            "--new",
            f"--filter-udp={game_ports_udp}",
            *hl, *hl_ex,
            "--lua-desync=fake:blob=fake_default_quic:repeats=10",
        ]

    return args


def build_strategy_gentle(services, game_ports_tcp="", game_ports_udp=""):
    """Gentle — fewer repeats, no tls_mod, less aggressive. Better for gaming anti-cheat."""
    svc_lists = []
    for svc in services:
        cfg = SERVICE_PROFILES.get(svc)
        if cfg:
            svc_lists.extend(cfg.get("hostlists", []))
    all_lists = list(dict.fromkeys(svc_lists + ["list-general.txt", "list-user.txt"]))
    exclude_lists = ["list-exclude.txt"]

    hl = _hostlist_args(all_lists)
    hl_ex = _hostlist_args(exclude_lists, exclude=True)

    tcp_ports = "80,443"
    udp_ports = "443"
    has_discord = "discord" in services
    has_gaming = "r6siege" in services or "steam" in services

    if has_discord:
        udp_ports += ",50000-50100"
    if has_gaming and game_ports_udp:
        udp_ports += f",{game_ports_udp}"

    args = [
        f"--wf-tcp-out={tcp_ports}",
        f"--wf-udp-out={udp_ports}",
        f"--lua-init=@{ZAPRET_DIR / 'lua' / 'zapret-lib.lua'}",
        f"--lua-init=@{ZAPRET_DIR / 'lua' / 'zapret-antidpi.lua'}",
        # QUIC
        "--filter-udp=443", "--filter-l7=quic", "--payload=quic_initial",
        *hl, *hl_ex,
        "--lua-desync=fake:blob=fake_default_quic:repeats=4",
        "--new",
        # TLS
        "--filter-tcp=443", "--filter-l7=tls", "--payload=tls_client_hello",
        *hl, *hl_ex,
        "--lua-desync=fake:blob=fake_default_tls:repeats=4:tcp_seq=-10000",
        "--lua-desync=multidisorder:pos=1,midsld",
        "--new",
        # HTTP
        "--filter-tcp=80", "--filter-l7=http", "--payload=http_req",
        *hl, *hl_ex,
        "--lua-desync=fake:blob=fake_default_http:repeats=4",
        "--lua-desync=multisplit:pos=method+2",
    ]

    if has_discord:
        args += [
            "--new",
            "--filter-udp=50000-50100", "--filter-l7=discord,stun",
            "--lua-desync=fake:blob=fake_default_quic:repeats=4",
        ]

    return args


def build_strategy_circular(services, game_ports_tcp="", game_ports_udp=""):
    """
    Circular auto — uses zapret2's circular() orchestrator to cycle through strategies.
    Best for discovering what works against your specific ISP.
    """
    svc_lists = []
    for svc in services:
        cfg = SERVICE_PROFILES.get(svc)
        if cfg:
            svc_lists.extend(cfg.get("hostlists", []))
    all_lists = list(dict.fromkeys(svc_lists + ["list-general.txt", "list-user.txt"]))
    exclude_lists = ["list-exclude.txt"]

    hl = _hostlist_args(all_lists)
    hl_ex = _hostlist_args(exclude_lists, exclude=True)
    hl_auto = [f"--hostlist-auto={AUTOHOSTLIST_FILE}"]

    tcp_ports = "80,443"
    udp_ports = "443"
    has_discord = "discord" in services
    if has_discord:
        udp_ports += ",50000-50100"

    args = [
        f"--wf-tcp-out={tcp_ports}",
        f"--wf-udp-out={udp_ports}",
        f"--lua-init=@{ZAPRET_DIR / 'lua' / 'zapret-lib.lua'}",
        f"--lua-init=@{ZAPRET_DIR / 'lua' / 'zapret-antidpi.lua'}",
        f"--lua-init=@{ZAPRET_DIR / 'lua' / 'zapret-auto.lua'}",
        # TLS with circular strategy rotation
        "--filter-tcp=443", "--filter-l7=tls", "--payload=tls_client_hello",
        *hl, *hl_ex, *hl_auto,
        "--lua-desync=circular",
        "--lua-desync=fake:blob=fake_default_tls:badseq:repeats=11:strategy=1:tls_mod=rnd,dupsid,sni=www.google.com",
        "--lua-desync=multidisorder:pos=1,midsld:strategy=2",
        "--lua-desync=fake:blob=fake_default_tls:badsum:strategy=1",
        "--lua-desync=multisplit:pos=1,midsld:strategy=2",
        "--new",
        # QUIC
        "--filter-udp=443", "--filter-l7=quic", "--payload=quic_initial",
        *hl, *hl_ex, *hl_auto,
        "--lua-desync=fake:blob=fake_default_quic:repeats=11",
        "--new",
        # HTTP
        "--filter-tcp=80", "--filter-l7=http", "--payload=http_req",
        *hl, *hl_ex, *hl_auto,
        "--lua-desync=fake:blob=fake_default_http:badseq:repeats=6",
        "--lua-desync=multisplit:pos=method+2",
    ]

    if has_discord:
        args += [
            "--new",
            "--filter-udp=50000-50100", "--filter-l7=discord,stun",
            "--lua-desync=fake:blob=fake_default_quic:repeats=6",
        ]

    return args


# --- Strategy registry ---

STRATEGIES = {
    "fake_tls_auto": {
        "name": "FAKE TLS AUTO (recommended)",
        "description": "Proven strategy from zapret-discord-youtube. Works for YouTube, Steam, Discord.",
        "builder": build_strategy_fake_tls_auto,
    },
    "gentle": {
        "name": "Gentle",
        "description": "Less aggressive, fewer repeats. Better for gaming (less anti-cheat risk).",
        "builder": build_strategy_gentle,
    },
    "circular": {
        "name": "Circular AUTO",
        "description": "Auto-rotates strategies per host. Best for finding what works on your ISP.",
        "builder": build_strategy_circular,
    },
}


# --- Service definitions ---

SERVICE_PROFILES = {
    "youtube": {
        "name": "YouTube",
        "description": "YouTube, YouTube Music, Google Video",
        "icon": "\u25B6",
        "hostlists": ["list-youtube.txt"],
    },
    "discord": {
        "name": "Discord",
        "description": "Chat, voice, video, screen share",
        "icon": "\u2B24",
        "hostlists": ["list-discord.txt"],
    },
    "telegram": {
        "name": "Telegram",
        "description": "Messages, calls, media",
        "icon": "\u2708",
        "hostlists": ["list-telegram.txt"],
    },
    "r6siege": {
        "name": "Rainbow Six Siege",
        "description": "Ubisoft Connect + game servers",
        "icon": "\u2694",
        "hostlists": ["list-gaming.txt"],
    },
    "steam": {
        "name": "Steam",
        "description": "Steam store, community, downloads",
        "icon": "\u2605",
        "hostlists": ["list-gaming.txt"],
    },
}


# --- GUI ---

class ZapretGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Zapret2 Launcher")
        self.root.geometry("780x750")
        self.root.resizable(True, True)
        self.root.configure(bg="#1a1a2e")

        self.process = None
        self.service_vars = {}
        self.strategy_var = tk.StringVar(value="fake_tls_auto")
        self.game_tcp_var = tk.StringVar(value="")
        self.game_udp_var = tk.StringVar(value="3074-3478")

        self._load_config()
        self._build_ui()
        self._update_status_display()

    # --- Config persistence ---

    def _load_config(self):
        self.saved_state = {}
        if CONFIG_FILE.exists():
            try:
                self.saved_state = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass

    def _save_config(self):
        state = {svc_id: var.get() for svc_id, var in self.service_vars.items()}
        state["strategy"] = self.strategy_var.get()
        state["game_tcp"] = self.game_tcp_var.get()
        state["game_udp"] = self.game_udp_var.get()
        try:
            CONFIG_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
        except OSError:
            pass

    # --- UI ---

    def _build_ui(self):
        style = ttk.Style()
        style.theme_use("clam")

        bg = "#1a1a2e"
        fg = "#e0e0e0"
        card_bg = "#16213e"

        style.configure("TFrame", background=bg)
        style.configure("Card.TFrame", background=card_bg)
        style.configure("TLabel", background=bg, foreground=fg, font=("Segoe UI", 10))
        style.configure("Title.TLabel", background=bg, foreground="#e94560", font=("Segoe UI", 18, "bold"))
        style.configure("Subtitle.TLabel", background=bg, foreground="#8888aa", font=("Segoe UI", 9))
        style.configure("CardDesc.TLabel", background=card_bg, foreground="#8888aa", font=("Segoe UI", 9))
        style.configure("Status.TLabel", background=bg, font=("Segoe UI", 11, "bold"))
        style.configure("TCheckbutton", background=card_bg, foreground=fg, font=("Segoe UI", 10))
        style.configure("TRadiobutton", background=bg, foreground=fg, font=("Segoe UI", 9))
        style.configure("Section.TLabel", background=bg, foreground="#e94560", font=("Segoe UI", 10, "bold"))

        # Scrollable main frame
        canvas = tk.Canvas(self.root, bg=bg, highlightthickness=0)
        scrollbar = ttk.Scrollbar(self.root, orient="vertical", command=canvas.yview)
        main_frame = ttk.Frame(canvas)
        main_frame.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=main_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        # Mouse wheel scroll
        def _on_mousewheel(event):
            canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        canvas.bind_all("<MouseWheel>", _on_mousewheel)

        content = ttk.Frame(main_frame)
        content.pack(fill=tk.X, padx=20, pady=10)

        # --- Header ---
        header = ttk.Frame(content)
        header.pack(fill=tk.X, pady=(0, 5))
        ttk.Label(header, text="Zapret2 Launcher", style="Title.TLabel").pack(side=tk.LEFT)
        self.status_label = ttk.Label(header, text="Stopped", style="Status.TLabel", foreground="#ff1744")
        self.status_label.pack(side=tk.RIGHT)

        ttk.Label(content, text="DPI bypass based on proven zapret-discord-youtube strategies",
                  style="Subtitle.TLabel").pack(anchor=tk.W)

        # --- Service checkboxes ---
        ttk.Label(content, text="Services", style="Section.TLabel").pack(anchor=tk.W, pady=(10, 5))

        cards_frame = ttk.Frame(content)
        cards_frame.pack(fill=tk.X)
        cards_frame.columnconfigure(0, weight=1)
        cards_frame.columnconfigure(1, weight=1)
        cards_frame.columnconfigure(2, weight=1)

        for idx, (svc_id, profile) in enumerate(SERVICE_PROFILES.items()):
            row, col = divmod(idx, 3)
            card = ttk.Frame(cards_frame, style="Card.TFrame", padding=10)
            card.grid(row=row, column=col, padx=4, pady=4, sticky="nsew")
            cards_frame.rowconfigure(row, weight=1)

            var = tk.BooleanVar(value=self.saved_state.get(svc_id, False))
            self.service_vars[svc_id] = var

            ttk.Checkbutton(card, variable=var,
                            text=f" {profile['icon']}  {profile['name']}",
                            style="TCheckbutton").pack(anchor=tk.W)
            ttk.Label(card, text=profile["description"],
                      style="CardDesc.TLabel").pack(anchor=tk.W, padx=(24, 0))

        # --- Strategy ---
        ttk.Label(content, text="Strategy", style="Section.TLabel").pack(anchor=tk.W, pady=(10, 5))

        saved_strategy = self.saved_state.get("strategy", "fake_tls_auto")
        self.strategy_var.set(saved_strategy)

        for strat_id, strat in STRATEGIES.items():
            f = ttk.Frame(content)
            f.pack(fill=tk.X)
            ttk.Radiobutton(f, text=strat["name"], variable=self.strategy_var,
                            value=strat_id, style="TRadiobutton").pack(side=tk.LEFT)
            ttk.Label(f, text=f"  {strat['description']}", style="Subtitle.TLabel").pack(side=tk.LEFT)

        # --- Game ports ---
        ttk.Label(content, text="Game Ports (for R6 Siege / Steam)", style="Section.TLabel").pack(anchor=tk.W, pady=(10, 5))

        ports_frame = ttk.Frame(content)
        ports_frame.pack(fill=tk.X)

        self.game_udp_var.set(self.saved_state.get("game_udp", "3074-3478"))
        self.game_tcp_var.set(self.saved_state.get("game_tcp", ""))

        ttk.Label(ports_frame, text="UDP:", style="TLabel").pack(side=tk.LEFT)
        tk.Entry(ports_frame, textvariable=self.game_udp_var, width=20,
                 bg="#16213e", fg="#e0e0e0", insertbackground="#e0e0e0",
                 font=("Consolas", 10)).pack(side=tk.LEFT, padx=(5, 15))
        ttk.Label(ports_frame, text="TCP:", style="TLabel").pack(side=tk.LEFT)
        tk.Entry(ports_frame, textvariable=self.game_tcp_var, width=20,
                 bg="#16213e", fg="#e0e0e0", insertbackground="#e0e0e0",
                 font=("Consolas", 10)).pack(side=tk.LEFT, padx=5)
        ttk.Label(ports_frame, text="(leave empty to skip)", style="Subtitle.TLabel").pack(side=tk.LEFT, padx=5)

        # --- Buttons ---
        ttk.Label(content, text="", style="TLabel").pack()  # spacer

        btn_frame = ttk.Frame(content)
        btn_frame.pack(fill=tk.X)

        self.start_btn = tk.Button(
            btn_frame, text="Start", font=("Segoe UI", 12, "bold"),
            bg="#00c853", fg="white", activebackground="#00a844",
            relief=tk.FLAT, padx=30, pady=8, cursor="hand2", command=self.start)
        self.start_btn.pack(side=tk.LEFT, padx=(0, 10))

        self.stop_btn = tk.Button(
            btn_frame, text="Stop", font=("Segoe UI", 12, "bold"),
            bg="#ff1744", fg="white", activebackground="#d50032",
            relief=tk.FLAT, padx=30, pady=8, cursor="hand2",
            command=self.stop, state=tk.DISABLED)
        self.stop_btn.pack(side=tk.LEFT, padx=(0, 10))

        tk.Button(
            btn_frame, text="Edit Domains", font=("Segoe UI", 9),
            bg="#0f3460", fg="white", activebackground="#16213e",
            relief=tk.FLAT, padx=15, pady=8, cursor="hand2",
            command=self._open_domain_editor).pack(side=tk.LEFT, padx=(0, 10))

        tk.Button(
            btn_frame, text="Copy CMD", font=("Segoe UI", 9),
            bg="#0f3460", fg="white", activebackground="#16213e",
            relief=tk.FLAT, padx=15, pady=8, cursor="hand2",
            command=self.copy_command).pack(side=tk.RIGHT)

        # --- Log ---
        ttk.Label(content, text="Log", style="Section.TLabel").pack(anchor=tk.W, pady=(10, 2))

        self.log_text = scrolledtext.ScrolledText(
            content, height=12, bg="#0d1117", fg="#c9d1d9",
            insertbackground="#c9d1d9", font=("Consolas", 9),
            relief=tk.FLAT, state=tk.DISABLED)
        self.log_text.pack(fill=tk.BOTH, expand=True, pady=(0, 5))

        # --- Status bar ---
        ttk.Label(content, text=f"winws2: {WINWS_BIN}  |  lists: {LISTS_DIR}",
                  style="Subtitle.TLabel").pack(anchor=tk.W)

    # --- Domain editor ---

    def _open_domain_editor(self):
        editor = tk.Toplevel(self.root)
        editor.title("Domain Lists Editor")
        editor.geometry("600x500")
        editor.configure(bg="#1a1a2e")

        notebook = ttk.Notebook(editor)
        notebook.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        list_files = [
            ("YouTube", "list-youtube.txt"),
            ("Discord", "list-discord.txt"),
            ("Telegram", "list-telegram.txt"),
            ("Gaming (R6/Steam)", "list-gaming.txt"),
            ("General", "list-general.txt"),
            ("User (custom)", "list-user.txt"),
            ("Exclude", "list-exclude.txt"),
            ("Autohostlist (auto)", "autohostlist.txt"),
        ]

        text_widgets = {}
        for tab_name, filename in list_files:
            frame = ttk.Frame(notebook)
            notebook.add(frame, text=tab_name)

            filepath = LISTS_DIR / filename
            content = ""
            if filepath.exists():
                try:
                    content = filepath.read_text(encoding="utf-8")
                except OSError:
                    content = f"# Error reading {filename}"

            txt = scrolledtext.ScrolledText(
                frame, bg="#0d1117", fg="#c9d1d9", insertbackground="#c9d1d9",
                font=("Consolas", 10), relief=tk.FLAT)
            txt.pack(fill=tk.BOTH, expand=True)
            txt.insert("1.0", content)
            text_widgets[filename] = txt

        def save_all():
            for filename, txt in text_widgets.items():
                filepath = LISTS_DIR / filename
                try:
                    filepath.write_text(txt.get("1.0", tk.END).rstrip() + "\n", encoding="utf-8")
                except OSError as e:
                    messagebox.showerror("Error", f"Cannot save {filename}: {e}")
                    return
            self._log("[Domain lists saved]")
            editor.destroy()

        btn_frame = ttk.Frame(editor)
        btn_frame.pack(fill=tk.X, padx=10, pady=(0, 10))

        tk.Button(btn_frame, text="Save All", font=("Segoe UI", 10, "bold"),
                  bg="#00c853", fg="white", relief=tk.FLAT, padx=20, pady=5,
                  command=save_all).pack(side=tk.LEFT)
        tk.Button(btn_frame, text="Cancel", font=("Segoe UI", 10),
                  bg="#555", fg="white", relief=tk.FLAT, padx=20, pady=5,
                  command=editor.destroy).pack(side=tk.LEFT, padx=10)

    # --- Logging ---

    def _log(self, msg):
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, msg + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _update_status_display(self):
        if self.process and self.process.poll() is None:
            self.status_label.configure(text="Running", foreground="#00c853")
            self.start_btn.configure(state=tk.DISABLED)
            self.stop_btn.configure(state=tk.NORMAL)
        else:
            self.status_label.configure(text="Stopped", foreground="#ff1744")
            self.start_btn.configure(state=tk.NORMAL)
            self.stop_btn.configure(state=tk.DISABLED)

    # --- Build & Run ---

    def _get_selected(self):
        return [svc_id for svc_id, var in self.service_vars.items() if var.get()]

    def _build_command(self):
        selected = self._get_selected()
        if not selected:
            return None

        strat_id = self.strategy_var.get()
        strat = STRATEGIES.get(strat_id, STRATEGIES["fake_tls_auto"])
        builder = strat["builder"]

        args = builder(
            selected,
            game_ports_tcp=self.game_tcp_var.get().strip(),
            game_ports_udp=self.game_udp_var.get().strip(),
        )

        return [str(WINWS_BIN)] + args

    def copy_command(self):
        cmd = self._build_command()
        if not cmd:
            messagebox.showwarning("Nothing selected", "Select at least one service.")
            return
        cmd_str = " ^\n  ".join(cmd)  # bat-style line continuation
        self.root.clipboard_clear()
        self.root.clipboard_append(cmd_str)
        self._log(f"[Copied to clipboard]\n{' '.join(cmd)}")

    def start(self):
        selected = self._get_selected()
        if not selected:
            messagebox.showwarning("Nothing selected", "Select at least one service.")
            return

        # Ensure autohostlist file exists
        ensure_list_file("autohostlist.txt")

        self._save_config()
        cmd = self._build_command()
        names = ", ".join(SERVICE_PROFILES[s]["name"] for s in selected)
        strat_name = STRATEGIES[self.strategy_var.get()]["name"]
        self._log(f"--- Starting: {names} ---")
        self._log(f"--- Strategy: {strat_name} ---")
        self._log(f"CMD: {' '.join(cmd)}\n")

        if not WINWS_BIN.exists():
            self._log(f"[ERROR] winws2.exe not found at: {WINWS_BIN}")
            self._log("Download zapret-win-bundle and place winws2.exe + cygwin1.dll +")
            self._log("WinDivert.dll + WinDivert64.sys into zapret2/binaries/")
            return

        try:
            self.process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                cwd=str(ZAPRET_DIR),
            )
            self._update_status_display()
            threading.Thread(target=self._read_output, daemon=True).start()
        except Exception as e:
            self._log(f"[ERROR] Failed to start: {e}")

    def _read_output(self):
        try:
            for line in self.process.stdout:
                self.root.after(0, self._log, line.rstrip())
        except Exception:
            pass
        finally:
            self.root.after(0, self._on_process_exit)

    def _on_process_exit(self):
        code = self.process.returncode if self.process else "?"
        self._log(f"--- Process exited (code {code}) ---\n")
        self._update_status_display()

    def stop(self):
        if self.process and self.process.poll() is None:
            self._log("--- Stopping... ---")
            self.process.terminate()
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
            self._update_status_display()
            self._log("--- Stopped ---\n")

    # --- Lifecycle ---

    def run(self):
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.mainloop()

    def _on_close(self):
        self._save_config()
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
        self.root.destroy()


if __name__ == "__main__":
    app = ZapretGUI()
    app.run()
