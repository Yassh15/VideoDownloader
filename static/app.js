(() => {
  const form = document.getElementById("fetch-form");
  const urlInput = document.getElementById("reel-url");
  const pasteBtn = document.getElementById("paste-btn");
  const clearBtn = document.getElementById("clear-btn");
  const fetchBtn = document.getElementById("fetch-btn");
  const statusBox = document.getElementById("status-box");

  const resultCard = document.getElementById("result-card");
  const resultGrid = document.getElementById("result-grid");
  const thumbImg = document.getElementById("thumb-img");
  const thumbFallback = document.getElementById("thumb-fallback");
  const durationBadge = document.getElementById("duration-badge");
  const formatButtons = Array.from(document.querySelectorAll(".format-option"));
  const qualitySelect = document.getElementById("quality-select");
  const downloadBtn = document.getElementById("download-btn");
  const downloadStatus = document.getElementById("download-status");
  const resetBtn = document.getElementById("reset-btn");

  const VIDEO_QUALITIES = [
    { value: "original", label: "Original (Best)" },
    { value: "1080", label: "1080p (HD)" },
    { value: "720", label: "720p (HD)" },
    { value: "480", label: "480p (SD)" },
    { value: "360", label: "360p (Small)" },
  ];

  const AUDIO_QUALITIES = [
    { value: "320", label: "320 kbps (Highest)" },
    { value: "192", label: "192 kbps (High)" },
    { value: "128", label: "128 kbps (Standard)" },
    { value: "96", label: "96 kbps (Small)" },
  ];

  let currentReel = null;
  let selectedFormat = "mp4";

  function showStatus(el, message, type = "info") {
    el.textContent = message;
    el.className = `status-box ${type}`;
  }

  function hideStatus(el) {
    el.textContent = "";
    el.className = "status-box hidden";
  }

  function idleDownloadLabel() {
    return selectedFormat === "mp3" ? "Download MP3" : "Download MP4";
  }

  function populateQualityOptions() {
    qualitySelect.textContent = "";
    const options = selectedFormat === "mp3" ? AUDIO_QUALITIES : VIDEO_QUALITIES;
    const defaultValue = selectedFormat === "mp3" ? "192" : "original";
    const sourceQuality =
      currentReel && currentReel.source_quality ? currentReel.source_quality : "";

    for (const item of options) {
      const opt = document.createElement("option");
      opt.value = item.value;
      if (item.value === "original" && sourceQuality) {
        opt.textContent = `Original (${sourceQuality})`;
      } else {
        opt.textContent = item.label;
      }
      if (item.value === defaultValue) opt.selected = true;
      qualitySelect.appendChild(opt);
    }
  }

  function loadingDownloadLabel() {
    const q = qualitySelect.value;
    if (selectedFormat === "mp3") {
      return `Converting to ${q} kbps MP3…`;
    }
    if (q && q !== "original") {
      return `Converting to ${q}p MP4…`;
    }
    return "Downloading MP4…";
  }

  function setFormat(fmt) {
    selectedFormat = fmt === "mp3" ? "mp3" : "mp4";
    for (const btn of formatButtons) {
      const isActive = btn.dataset.format === selectedFormat;
      btn.classList.toggle("active", isActive);
      btn.setAttribute("aria-checked", isActive ? "true" : "false");
    }
    populateQualityOptions();
    if (!downloadBtn.disabled) {
      const label = downloadBtn.querySelector(".btn-label");
      if (label) label.textContent = idleDownloadLabel();
    }
    hideStatus(downloadStatus);
  }

  function setButtonLoading(btn, loading, loadingLabel, idleLabel) {
    btn.disabled = loading;
    const label = btn.querySelector(".btn-label");
    const spinner = btn.querySelector(".spinner");
    const dlIcon = btn.querySelector(".dl-icon");
    if (label) label.textContent = loading ? loadingLabel : idleLabel;
    if (spinner) spinner.classList.toggle("hidden", !loading);
    if (dlIcon) dlIcon.classList.toggle("hidden", loading);
  }

  function updateClearVisibility() {
    clearBtn.classList.toggle("hidden", !urlInput.value.trim());
  }

  function renderReel(data) {
    currentReel = data;
    hideStatus(downloadStatus);

    resultGrid.classList.toggle("landscape", data.orientation === "landscape");

    if (data.duration_label) {
      durationBadge.textContent = data.duration_label;
      durationBadge.classList.remove("hidden");
    } else {
      durationBadge.classList.add("hidden");
    }

    if (data.thumbnail) {
      thumbFallback.classList.add("hidden");
      thumbImg.classList.remove("hidden");
      thumbImg.onerror = () => {
        thumbImg.classList.add("hidden");
        thumbFallback.classList.remove("hidden");
      };
      thumbImg.src = data.thumbnail;
    } else {
      thumbImg.removeAttribute("src");
      thumbImg.classList.add("hidden");
      thumbFallback.classList.remove("hidden");
    }

    setFormat(selectedFormat);
    resultCard.classList.remove("hidden");
  }

  async function fetchReel(rawUrl) {
    const url = (rawUrl || "").trim();
    if (!url) {
      showStatus(statusBox, "Please paste an Instagram or YouTube link first.", "error");
      urlInput.focus();
      return;
    }

    hideStatus(statusBox);
    setButtonLoading(fetchBtn, true, "Fetching…", "Fetch");

    try {
      const res = await fetch("/fetch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ url }),
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        resultCard.classList.add("hidden");
        showStatus(statusBox, data.error || "Could not fetch this video.", "error");
        return;
      }

      renderReel(data);
      resultCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
    } catch {
      showStatus(
        statusBox,
        "Could not reach the server. Make sure app.py is running.",
        "error"
      );
    } finally {
      setButtonLoading(fetchBtn, false, "Fetching…", "Fetch");
    }
  }

  async function downloadReel() {
    if (!currentReel) return;

    const fmt = selectedFormat;
    const quality = qualitySelect.value || (fmt === "mp3" ? "192" : "original");
    hideStatus(downloadStatus);
    setButtonLoading(downloadBtn, true, loadingDownloadLabel(), idleDownloadLabel());
    showStatus(
      downloadStatus,
      fmt === "mp3"
        ? `Converting audio to ${quality} kbps MP3…`
        : quality !== "original"
          ? `Converting video to ${quality}p MP4…`
          : "Fetching the MP4 video…",
      "info"
    );

    try {
      const res = await fetch("/download", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: currentReel.url,
          output_format: fmt,
          quality,
        }),
      });

      if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        showStatus(downloadStatus, data.error || "Download failed.", "error");
        return;
      }

      const filename =
        res.headers.get("X-Download-Filename") ||
        `video_${currentReel.id || "media"}.${fmt}`;

      const blob = await res.blob();
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = objectUrl;
      anchor.download = filename;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      setTimeout(() => URL.revokeObjectURL(objectUrl), 10000);

      showStatus(downloadStatus, `Saved as ${filename}`, "success");
    } catch {
      showStatus(
        downloadStatus,
        "Connection dropped while downloading. Please try again.",
        "error"
      );
    } finally {
      setButtonLoading(downloadBtn, false, loadingDownloadLabel(), idleDownloadLabel());
    }
  }

  for (const btn of formatButtons) {
    btn.addEventListener("click", () => {
      if (downloadBtn.disabled) return;
      setFormat(btn.dataset.format);
    });
  }

  form.addEventListener("submit", (e) => {
    e.preventDefault();
    fetchReel(urlInput.value);
  });

  urlInput.addEventListener("input", () => {
    updateClearVisibility();
    hideStatus(statusBox);
  });

  clearBtn.addEventListener("click", () => {
    urlInput.value = "";
    updateClearVisibility();
    hideStatus(statusBox);
    urlInput.focus();
  });

  pasteBtn.addEventListener("click", async () => {
    try {
      const text = await navigator.clipboard.readText();
      if (text) {
        urlInput.value = text.trim();
        updateClearVisibility();
        hideStatus(statusBox);
        urlInput.focus();
      }
    } catch {
      showStatus(
        statusBox,
        "Clipboard access was blocked by the browser. Press Ctrl+V to paste instead.",
        "info"
      );
      urlInput.focus();
    }
  });

  downloadBtn.addEventListener("click", downloadReel);

  resetBtn.addEventListener("click", () => {
    currentReel = null;
    resultCard.classList.add("hidden");
    hideStatus(downloadStatus);
    hideStatus(statusBox);
    urlInput.value = "";
    updateClearVisibility();
    urlInput.focus();
  });

  populateQualityOptions();
  updateClearVisibility();
})();
