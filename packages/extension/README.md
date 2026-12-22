# Diglota Clipper (MV3 Browser Extension)

Capture the active webpage or highlighted selection from Chrome, Edge, or Firefox and send it straight to your local Diglota app to weave into a bilingual lesson.

## Prerequisites

Start Diglota locally before clipping:

- Web server: `python run.py` (default `http://127.0.0.1:8787`)
- Windows desktop app: `Diglota.exe` (automatically binds `127.0.0.1:18787`–`18791`)

Make sure an AI model is configured in Diglota **Settings** (or `.env`) for weaving.

## Install from source (zero build step)

### Chrome and Microsoft Edge

1. Open `chrome://extensions` (Chrome) or `edge://extensions` (Edge).
2. Enable **Developer mode**.
3. Click **Load unpacked** and select `packages/extension/`.

### Firefox (121+)

1. Open `about:debugging#/runtime/this-firefox`.
2. Click **Load Temporary Add-on…**.
3. Select `packages/extension/manifest.json`.

## Usage

- Click the **Diglota Clipper** toolbar icon on any article to preview the extracted title, word count, and excerpt, choose **Whole page**, **Selection**, or **Edit text**, pick level/ratio/weave mode, and click **Weave & save to Diglota**.
- Right-click any page or highlighted text and choose **Weave this page in Diglota** or **Weave selection in Diglota** to queue a weave directly in the background.
- Progress shows on the toolbar badge; when a lesson finishes, click the notification or **Read it** inside the popup to open the lesson in Diglota.

## Custom port and extension pinning

- **Custom server port.** Open the extension's **Settings** page to enter a custom loopback URL (for example `http://127.0.0.1:9000`) and run **Test connection**.
- **Pin extension ID.** Copy your extension ID from the extension's **Settings** page and set `DIGLOT_ALLOWED_EXTENSION_IDS=<your-id>` in Diglota's `.env` file to restrict local API access to that exact extension. On Firefox, Clipper sends a per-profile UUID (shown in Settings) rather than the manifest add-on ID (`clipper@diglota.local`), so always copy the UUID displayed in Settings.

## Syncing shared assets and packaging

Shared CSS tokens, API/DOM/control helpers, and icons live in `packages/ui/static/` and `packages/win/assets/diglota.ico`. Keep `packages/extension/vendor/` and `packages/extension/icons/` synced with:

```bash
python tools/sync_extension_assets.py
python tools/sync_extension_assets.py --check
python tools/build_extension.py
```
