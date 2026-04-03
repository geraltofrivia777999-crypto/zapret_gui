"""
Zapret2 GUI Launcher for Windows
Graphical interface for managing DPI bypass profiles for various services.
"""

import subprocess
import threading
import os
import sys
import json
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox
from pathlib import Path

# --- Configuration ---

ZAPRET_DIR = Path(__file__).parent / "zapret2"
WINWS_BIN = ZAPRET_DIR / "binaries" / "winws2.exe"
LUA_DIR = ZAPRET_DIR / "lua"
FAKE_DIR = ZAPRET_DIR / "files" / "fake"
CONFIG_FILE = Path(__file__).parent / "gui_config.json"

# If winws2.exe not found in binaries, try current dir
if not WINWS_BIN.exists():
    WINWS_BIN = ZAPRET_DIR / "winws2.exe"
if not WINWS_BIN.exists():
    WINWS_BIN = Path("winws2.exe")


# --- Service Profiles ---

SERVICE_PROFILES = {
    "youtube": {
        "name": "YouTube",
        "description": "YouTube video + YouTube Music",
        "icon": "\u25B6",
        "color": "#FF0000",
        "args": [
            # HTTPS (TLS)
            "--wf-tcp-out=443",
            "--wf-udp-out=443",
            "--filter-tcp=443", "--filter-l7=tls", "--payload=tls_client_hello",
            "--lua-desync=fake:blob=fake_default_tls:tcp_md5:tcp_seq=-10000",
            "--lua-desync=multidisorder:pos=1,midsld",
            "--new",
            # QUIC (for YouTube uses QUIC heavily)
            "--filter-udp=443", "--filter-l7=quic", "--payload=quic_initial",
            "--lua-desync=fake:blob=fake_default_quic:repeats=6",
            "--lua-desync=multidisorder:pos=1,midsld",
        ],
    },
    "discord": {
        "name": "Discord",
        "description": "Chat, voice, video, screen share",
        "icon": "\u2B24",
        "color": "#5865F2",
        "args": [
            # HTTPS
            "--wf-tcp-out=443",
            "--wf-udp-out=443,50000-50099",
            "--filter-tcp=443", "--filter-l7=tls", "--payload=tls_client_hello",
            "--lua-desync=fake:blob=fake_default_tls:tcp_md5:tcp_seq=-10000",
            "--lua-desync=multidisorder:pos=1,midsld",
            "--new",
            # QUIC
            "--filter-udp=443", "--filter-l7=quic", "--payload=quic_initial",
            "--lua-desync=fake:blob=fake_default_quic:repeats=6",
            "--new",
            # Discord voice/media (UDP 50000-50099)
            "--filter-udp=50000-50099", "--filter-l7=stun,discord",
            "--lua-desync=fake:repeats=6",
        ],
    },
    "telegram": {
        "name": "Telegram",
        "description": "Messages, calls, media",
        "icon": "\u2708",
        "color": "#26A5E4",
        "args": [
            "--wf-tcp-out=80,443,5222",
            "--wf-udp-out=443",
            # HTTP
            "--filter-tcp=80", "--filter-l7=http", "--payload=http_req",
            "--lua-desync=fake:blob=fake_default_http:tcp_md5",
            "--lua-desync=multisplit:pos=method+2",
            "--new",
            # HTTPS
            "--filter-tcp=443,5222", "--filter-l7=tls", "--payload=tls_client_hello",
            "--lua-desync=fake:blob=fake_default_tls:tcp_md5:tcp_seq=-10000",
            "--lua-desync=multidisorder:pos=1,midsld",
            "--new",
            # QUIC
            "--filter-udp=443", "--filter-l7=quic", "--payload=quic_initial",
            "--lua-desync=fake:blob=fake_default_quic:repeats=6",
        ],
    },
    "r6siege": {
        "name": "Rainbow Six Siege",
        "description": "Ubisoft Connect + game servers",
        "icon": "\u2694",
        "color": "#E8A117",
        "args": [
            "--wf-tcp-out=80,443",
            "--wf-udp-out=443,3074-3478",
            # HTTP (Ubisoft launcher)
            "--filter-tcp=80", "--filter-l7=http", "--payload=http_req",
            "--lua-desync=fake:blob=fake_default_http:tcp_md5",
            "--lua-desync=multisplit:pos=method+2",
            "--new",
            # HTTPS (Ubisoft Connect, auth)
            "--filter-tcp=443", "--filter-l7=tls", "--payload=tls_client_hello",
            "--lua-desync=fake:blob=fake_default_tls:tcp_md5:tcp_seq=-10000",
            "--lua-desync=multidisorder:pos=1,midsld",
            "--new",
            # QUIC
            "--filter-udp=443", "--filter-l7=quic", "--payload=quic_initial",
            "--lua-desync=fake:blob=fake_default_quic:repeats=6",
            "--new",
            # Game UDP traffic
            "--filter-udp=3074-3478",
            "--lua-desync=fake:repeats=6",
        ],
    },
}

# Combined profile merges all unique ports for --wf-* flags
# and concatenates all --filter/--lua-desync blocks separated by --new


def build_combined_args(selected_services):
    """Build a combined winws2 argument list from selected service profiles."""
    tcp_ports = set()
    udp_ports = set()
    filter_blocks = []

    for svc_id in selected_services:
        profile = SERVICE_PROFILES[svc_id]
        args = profile["args"]

        # Extract wf ports
        for arg in args:
            if arg.startswith("--wf-tcp-out="):
                tcp_ports.update(arg.split("=", 1)[1].split(","))
            elif arg.startswith("--wf-udp-out="):
                udp_ports.update(arg.split("=", 1)[1].split(","))

        # Extract filter blocks, split by --new, exclude --wf-* args
        non_wf = [a for a in args if not a.startswith("--wf-")]
        # Split into sub-blocks by --new
        current_block = []
        for a in non_wf:
            if a == "--new":
                if current_block:
                    filter_blocks.append(current_block)
                    current_block = []
            else:
                current_block.append(a)
        if current_block:
            filter_blocks.append(current_block)

    if not filter_blocks:
        return []

    # Build combined command
    combined = []
    if tcp_ports:
        combined.append(f"--wf-tcp-out={','.join(sorted(tcp_ports))}")
    if udp_ports:
        combined.append(f"--wf-udp-out={','.join(sorted(udp_ports))}")

    # Deduplicate filter blocks by their string representation
    seen = set()
    for block in filter_blocks:
        key = " ".join(block)
        if key not in seen:
            seen.add(key)
            if any(a.startswith("--filter-") for a in combined):
                combined.append("--new")
            combined.extend(block)

    # Remove trailing --new if present
    while combined and combined[-1] == "--new":
        combined.pop()

    return combined


# --- Strategy Presets ---

STRATEGY_PRESETS = {
    "default": {
        "name": "Default (recommended)",
        "description": "Balanced strategy, works in most cases",
        "modifications": {},
    },
    "aggressive": {
        "name": "Aggressive",
        "description": "More fake packets, higher repeat count. Try if default doesn't work",
        "modifications": {
            "repeats=6": "repeats=12",
            "tcp_seq=-10000": "tcp_seq=-20000",
        },
    },
    "gentle": {
        "name": "Gentle",
        "description": "Minimal modifications. Less likely to trigger game anti-cheat",
        "modifications": {
            "repeats=6": "repeats=2",
            ":tcp_md5": "",
        },
    },
}


def apply_strategy(args, preset_id):
    """Apply strategy preset modifications to arguments."""
    if preset_id == "default":
        return args
    preset = STRATEGY_PRESETS.get(preset_id)
    if not preset:
        return args
    mods = preset["modifications"]
    result = []
    for arg in args:
        modified = arg
        for old, new in mods.items():
            modified = modified.replace(old, new)
        result.append(modified)
    return result


# --- GUI Application ---

class ZapretGUI:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Zapret2 Launcher")
        self.root.geometry("700x620")
        self.root.resizable(True, True)
        self.root.configure(bg="#1a1a2e")

        self.process = None
        self.service_vars = {}
        self.strategy_var = tk.StringVar(value="default")
        self.status_var = tk.StringVar(value="Stopped")

        self._load_config()
        self._build_ui()
        self._update_status_display()

    def _load_config(self):
        """Load saved checkbox states."""
        self.saved_state = {}
        if CONFIG_FILE.exists():
            try:
                self.saved_state = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                pass

    def _save_config(self):
        """Save checkbox states to file."""
        state = {svc_id: var.get() for svc_id, var in self.service_vars.items()}
        state["strategy"] = self.strategy_var.get()
        try:
            CONFIG_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
        except OSError:
            pass

    def _build_ui(self):
        style = ttk.Style()
        style.theme_use("clam")

        # Dark theme colors
        bg = "#1a1a2e"
        fg = "#e0e0e0"
        card_bg = "#16213e"
        accent = "#0f3460"
        green = "#00c853"
        red = "#ff1744"

        style.configure("TFrame", background=bg)
        style.configure("Card.TFrame", background=card_bg)
        style.configure("TLabel", background=bg, foreground=fg, font=("Segoe UI", 10))
        style.configure("Title.TLabel", background=bg, foreground="#e94560",
                        font=("Segoe UI", 18, "bold"))
        style.configure("Subtitle.TLabel", background=bg, foreground="#8888aa",
                        font=("Segoe UI", 9))
        style.configure("CardTitle.TLabel", background=card_bg, foreground=fg,
                        font=("Segoe UI", 11, "bold"))
        style.configure("CardDesc.TLabel", background=card_bg, foreground="#8888aa",
                        font=("Segoe UI", 9))
        style.configure("Status.TLabel", background=bg, font=("Segoe UI", 11, "bold"))
        style.configure("TCheckbutton", background=card_bg, foreground=fg,
                        font=("Segoe UI", 10))
        style.configure("TRadiobutton", background=bg, foreground=fg,
                        font=("Segoe UI", 9))

        # --- Header ---
        header = ttk.Frame(self.root)
        header.pack(fill=tk.X, padx=20, pady=(15, 5))
        ttk.Label(header, text="Zapret2 Launcher", style="Title.TLabel").pack(side=tk.LEFT)
        self.status_label = ttk.Label(header, text="Stopped", style="Status.TLabel",
                                       foreground=red)
        self.status_label.pack(side=tk.RIGHT)

        ttk.Label(self.root, text="Select services to unblock and press Start",
                  style="Subtitle.TLabel").pack(padx=20, anchor=tk.W)

        # --- Service Cards ---
        cards_frame = ttk.Frame(self.root)
        cards_frame.pack(fill=tk.X, padx=20, pady=10)
        cards_frame.columnconfigure(0, weight=1)
        cards_frame.columnconfigure(1, weight=1)

        for idx, (svc_id, profile) in enumerate(SERVICE_PROFILES.items()):
            row, col = divmod(idx, 2)
            card = ttk.Frame(cards_frame, style="Card.TFrame", padding=12)
            card.grid(row=row, column=col, padx=5, pady=5, sticky="nsew")
            cards_frame.rowconfigure(row, weight=1)

            top_row = ttk.Frame(card, style="Card.TFrame")
            top_row.pack(fill=tk.X)

            var = tk.BooleanVar(value=self.saved_state.get(svc_id, False))
            self.service_vars[svc_id] = var

            cb = ttk.Checkbutton(top_row, variable=var,
                                 text=f" {profile['icon']}  {profile['name']}",
                                 style="TCheckbutton")
            cb.pack(side=tk.LEFT)

            ttk.Label(card, text=profile["description"],
                      style="CardDesc.TLabel").pack(anchor=tk.W, padx=(24, 0))

        # --- Strategy Selection ---
        strategy_frame = ttk.Frame(self.root)
        strategy_frame.pack(fill=tk.X, padx=20, pady=(5, 0))
        ttk.Label(strategy_frame, text="Strategy:", style="TLabel",
                  font=("Segoe UI", 10, "bold")).pack(side=tk.LEFT)

        saved_strategy = self.saved_state.get("strategy", "default")
        self.strategy_var.set(saved_strategy)

        for preset_id, preset in STRATEGY_PRESETS.items():
            rb = ttk.Radiobutton(strategy_frame, text=preset["name"],
                                 variable=self.strategy_var, value=preset_id,
                                 style="TRadiobutton")
            rb.pack(side=tk.LEFT, padx=(15, 0))

        # --- Buttons ---
        btn_frame = ttk.Frame(self.root)
        btn_frame.pack(fill=tk.X, padx=20, pady=10)

        self.start_btn = tk.Button(
            btn_frame, text="Start", font=("Segoe UI", 12, "bold"),
            bg="#00c853", fg="white", activebackground="#00a844",
            relief=tk.FLAT, padx=30, pady=8, cursor="hand2",
            command=self.start,
        )
        self.start_btn.pack(side=tk.LEFT, padx=(0, 10))

        self.stop_btn = tk.Button(
            btn_frame, text="Stop", font=("Segoe UI", 12, "bold"),
            bg="#ff1744", fg="white", activebackground="#d50032",
            relief=tk.FLAT, padx=30, pady=8, cursor="hand2",
            command=self.stop, state=tk.DISABLED,
        )
        self.stop_btn.pack(side=tk.LEFT)

        copy_btn = tk.Button(
            btn_frame, text="Copy CMD", font=("Segoe UI", 9),
            bg="#0f3460", fg="white", activebackground="#16213e",
            relief=tk.FLAT, padx=15, pady=8, cursor="hand2",
            command=self.copy_command,
        )
        copy_btn.pack(side=tk.RIGHT)

        # --- Log Output ---
        log_label = ttk.Label(self.root, text="Log:", style="TLabel",
                              font=("Segoe UI", 9, "bold"))
        log_label.pack(padx=20, anchor=tk.W)

        self.log_text = scrolledtext.ScrolledText(
            self.root, height=10, bg="#0d1117", fg="#c9d1d9",
            insertbackground="#c9d1d9", font=("Consolas", 9),
            relief=tk.FLAT, state=tk.DISABLED,
        )
        self.log_text.pack(fill=tk.BOTH, expand=True, padx=20, pady=(2, 15))

        # --- Winws path label ---
        path_label = ttk.Label(
            self.root, text=f"winws2: {WINWS_BIN}",
            style="Subtitle.TLabel",
        )
        path_label.pack(padx=20, pady=(0, 5), anchor=tk.W)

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

    def _get_selected(self):
        return [svc_id for svc_id, var in self.service_vars.items() if var.get()]

    def _build_command(self):
        selected = self._get_selected()
        if not selected:
            return None

        args = build_combined_args(selected)
        args = apply_strategy(args, self.strategy_var.get())

        cmd = [str(WINWS_BIN)] + args
        return cmd

    def copy_command(self):
        cmd = self._build_command()
        if not cmd:
            messagebox.showwarning("Nothing selected", "Select at least one service.")
            return
        cmd_str = " ".join(cmd)
        self.root.clipboard_clear()
        self.root.clipboard_append(cmd_str)
        self._log(f"[Copied to clipboard]\n{cmd_str}")

    def start(self):
        selected = self._get_selected()
        if not selected:
            messagebox.showwarning("Nothing selected", "Select at least one service.")
            return

        self._save_config()
        cmd = self._build_command()
        names = ", ".join(SERVICE_PROFILES[s]["name"] for s in selected)
        strategy = STRATEGY_PRESETS[self.strategy_var.get()]["name"]
        self._log(f"--- Starting: {names} | Strategy: {strategy} ---")
        self._log(f"CMD: {' '.join(cmd)}\n")

        if not WINWS_BIN.exists():
            self._log(f"[ERROR] winws2.exe not found at: {WINWS_BIN}")
            self._log("Place winws2.exe (with cygwin1.dll, WinDivert.dll, WinDivert64.sys)")
            self._log("into the zapret2/binaries/ directory.")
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
