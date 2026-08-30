# LitLens Pro

Mobile-first Literature assistant and 3v3 bot arena. Static GitHub Pages app; no backend required.

## Deploy on GitHub Pages

1. Put the files in this folder at the root of a GitHub repository.
2. In **Settings → Pages**, deploy from your main branch/root.
3. Open the Pages URL in Safari/Chrome.
4. On iPhone, use **Share → Add to Home Screen** for an app-like launcher.

Game state is stored in the local browser.

## Modes

- **Live Assist** — LitLens recommends moves for your seat against real-life players. Only your private hand is entered.
- **3v3 Arena** — full referee deal for LitLens, uploaded Python bots, or manually entered external bots.

## Uploaded Python bots

In 3v3 Arena, choose **Uploaded Friend Bot** and upload a `player.py` containing a compatible `Player` class. LitLens validates the reference Player contract and runs it locally in a Web Worker with Pyodide.

The first Python-bot use on a device requires internet access to download the Pyodide runtime. See [`FRIEND_BOT.md`](./FRIEND_BOT.md) for the exact interface and move formats.

## Files

- `index.html` — complete LitLens UI and JS solver/referee
- `friend-bot-worker.js` — off-main-thread Python runtime controller
- `friend_bot_bridge.py` — Player/Game compatibility shim
- `utils.py` — reference Literature card/set helpers
- `manifest.webmanifest` — home-screen metadata
- `icon-180.png`, `icon-192.png`, `icon-512.png` — app icons
