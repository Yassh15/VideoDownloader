# ReelDrop — Instagram & YouTube Downloader

A minimal, self-hosted **HTML/CSS/JS frontend + Python backend** web app to download public Instagram Reels, YouTube Videos, and YouTube Shorts as **MP4 or MP3** with selectable quality — no external API keys required.

## Files

- `app.py` — Flask backend (`/fetch`, `/download`, `/thumbnail`, `/health`) using `yt-dlp` + `ffmpeg`
- `static/index.html`, `static/styles.css`, `static/app.js` — Single-page responsive frontend
- `Dockerfile` & `render.yaml` — Ready-to-deploy container setup for **Render**, **Hugging Face Spaces**, or **Google Cloud Run**
- `requirements.txt` — Python dependencies (`flask`, `yt-dlp`, plus `gunicorn` on Linux and `imageio-ffmpeg` on Windows)
- `run.bat` — Windows local launcher

---

## Run locally (Windows)

Double-click `run.bat` or run:

```powershell
.\.venv\Scripts\python.exe app.py
```

Then open `http://127.0.0.1:5000`.

---

## Deploy free (Render — no credit card)

1. Create a new **GitHub repository** and push this project folder to it (`.venv` is ignored automatically via `.gitignore`).
2. Sign in to [Render](https://render.com) with your GitHub account.
3. Click **New + → Blueprint** (or **New + → Web Service** → choose your repo).
4. Render automatically detects `render.yaml` and `Dockerfile` on the **Free** plan.
5. Click **Apply / Create Web Service**.
6. Wait a couple of minutes for the Docker build — Render will give you a live HTTPS link like:
   `https://reeldrop-downloader.onrender.com`

### Alternative: Hugging Face Spaces (Free Docker)

1. Create a new Space on [Hugging Face](https://huggingface.co/spaces) and choose **Docker** (Blank) as the SDK.
2. Upload/push the project files (`Dockerfile`, `requirements.txt`, `app.py`, `static/`).
3. Hugging Face automatically builds and serves port `7860` with a public HTTPS link.

### Cloud hosting caveats

- **IP blocks:** YouTube and Instagram frequently rate-limit or block datacenter IP ranges (e.g., *"Sign in to confirm you're not a bot"* or login walls). If a link fails in the cloud, running `run.bat` locally uses your home IP.
- **Sleep on idle:** Free Render services sleep after ~15 minutes of inactivity and take ~30–60 seconds to wake on the first visit.
- **CPU/RAM limits:** Free tiers have limited RAM/CPU, so long 1080p MP4 conversions may be slow or time out.
- **Updating `yt-dlp`:** Redeploying rebuilds the Docker image and automatically pulls the latest `yt-dlp`. Locally, run:
  ```powershell
  .\.venv\Scripts\pip.exe install -U yt-dlp
  ```
