<p align="center"><img src="static/icon-192.png" alt="Focal" width="84"></p>
<h1 align="center">Focal</h1>
<p align="center"><strong>Self-hosted lab assistant for multi-day experiments, project progress, RNA-Seq library tracking, and interactive Markdown protocols.</strong><br>
Access your synced workspace from native macOS and Windows desktop applets or iPhone.</p>

---

## Features

- **Today & Multi-Day Experiment Planner:** Stamp reusable multi-day workflows (`Day 0` $\rightarrow$ `Day +1` $\rightarrow$ `Day +2`) onto calendar dates, automatically carry over unfinished bench steps, and subscribe via live one-way `.ics` feeds in Apple Calendar, Google Calendar, or Outlook.
- **Workspace Project Progress:** Syncs top-level `README.md` summaries and dated `CHANGELOG.md` entries across project directories (strictly ignoring any `restricted/` subfolders), paired with per-project milestones, blockers, next actions, and sample cohort funnels.
- **RNA-Seq Library Tracker (LCM & BULK):** Track FFPE laser-capture microdissection (`LCM`) and pre-isolated RNA (`BULK`) cDNA libraries across projects and cohorts—ordered naturally by block ID with color-highlighted tissue compartments, TapeStation/qPCR QC metrics, pooling dates, sequencing read depths, and `.xlsx`/`.csv` import/export.
- **Interactive Markdown Protocols:** Plain `.md` SOPs where `- [ ]` steps with durations (`15 min`, `30 sec`, `1 hr`) render interactive checkboxes + live countdown timers, and reagent tables with a `1x (µL)` column become live $N$-sample master-mix calculators.
- **Account Sync & Privacy:** Unauthenticated visitors see only a Sign-In screen. Public registration locks automatically after the first administrator account is created, and each account has physically isolated SQLite and protocol storage synced across all signed-in devices.
- **One-Click In-App Updates:** Pull the latest commits from GitHub and reload the background service—or update the native Mac/Windows desktop wrapper in place—directly from the **Update** button inside the app.

---

## Server Setup (Linux / macOS)

Requires Python 3.11+ and [`uv`](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/gitskng/focal.git
cd focal
uv sync

# Optional: configure default projects directory outside the repo
mkdir -p ~/.config
echo 'FOCAL_DEFAULT_PROJECTS_DIR="/path/to/your/projects"' > ~/.config/focal.env
chmod 600 ~/.config/focal.env

# Run directly
./focal serve --port 8765

# Or install ~/.local/bin/focal + 24/7 systemd user service (Linux)
./focal install-service --port 8765 --enable
```

Open `http://<your-server>:8765` once to create your administrator account (which immediately locks public sign-up).

---

## Native Desktop & Mobile Apps

### macOS (`Focal.app` — AppKit + WKWebView)
Download `Focal-macOS-*.dmg` from **Releases**, or build and install straight from your running server in one command:
```bash
curl -fsSL http://<your-server>:8765/mac-install.sh | bash
```
- Supports **Direct Server URL** (VPN / Tailscale / LAN) and **Automatic SSH Tunnel** (`Focal → Server Connection…` or `⌘,`).
- Shortcuts: `⌘1`..`⌘5` views, `⌘N` New Item, `⇧⌘N` New Window, `⌘F` Filter.

### Windows 10 / 11 x64 (`Focal.exe` — WinForms + Edge WebView2)
Download `Focal-Windows-x64.zip` from **Releases**, or compile and install straight from your running server in PowerShell (uses Windows' built-in `.NET Framework 4.8` `csc.exe`, no Visual Studio needed):
```powershell
irm http://<your-server>:8765/win-install.ps1 | iex
```
- Adds **Focal** to the Windows Start Menu (`%LOCALAPPDATA%\Programs\Focal\Focal.exe`).
- Press `Ctrl+,` anytime to configure **Direct Server URL** or **Automatic OpenSSH Tunnel**.
- Shortcuts: `Ctrl+1`..`5` views, `Ctrl+N` New Item, `Ctrl+Shift+N` New Window, `Ctrl+F` Filter, `F5` Reload, `F11` Full Screen.

### iPhone / iPad (Full-Screen Home Screen App)
Open `http://<your-server>:8765` in Safari $\rightarrow$ **Share** $\rightarrow$ **Add to Home Screen**.

---

## CLI (`focal`)

```bash
focal user list
focal user add <username> [--projects-dir /path/to/projects]
focal brief [--json]
focal sync
focal project list
focal task add "Section FFPE batch B01" --date today --time 09:30
focal rnaseq list --type LCM --project Unknown_Primary
focal rnaseq import raw_library_prep_summary.xlsx
focal update
```

## License

[MIT](LICENSE)
