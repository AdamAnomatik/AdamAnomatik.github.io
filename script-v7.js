/* EmDiSoftware main script build v21 */
(() => {
  const storageKey = "emdisoftware-language";
  const dlCacheKey = "emdisoftware-gh-downloads-v4";
  const dlCacheTtlMs = 15 * 60 * 1000;

  const root = document.documentElement;
  const langButton = document.querySelector(".language-switch");
  const contactButton = document.querySelector(".contact-button");
  const contactDialog = document.getElementById("contact-dialog");
  const contactCloseButton = document.querySelector(".contact-dialog__close");
  const contactCopyButton = document.querySelector(".contact-copy-button");

  const supportButton = document.querySelector(".support-button");
  const supportDialog = document.getElementById("support-dialog");
  const supportCloseButton = document.querySelector(".support-dialog__close");

  const previewDialog = document.getElementById("preview-dialog");
  const previewCloseButton = document.querySelector(".preview-dialog__close");
  const previewBody = document.getElementById("preview-dialog-body");
  const previewTitle = document.getElementById("preview-dialog-title");
  const previewTriggers = document.querySelectorAll("[data-preview-ru]");

  const filterTabs = document.querySelectorAll(".filter-tab[data-filter]");
  const catalogGrid = document.getElementById("catalog-grid");
  const totalRu = document.getElementById("total-downloads-ru");
  const totalWordRu = document.getElementById("total-downloads-word-ru");
  const totalEn = document.getElementById("total-downloads-en");

  const trackedRepos = [
    "Simpltask-Releases",
    "SimplNote-Releases",
    "SimplPlayer-Releases",
    "Pidjmail-Releases",
    "SimplPDF-Releases",
    "Wave",
    "DesktopCopy-Releases",
    "SimplClip-Releases",
    "SimplPass-Releases"
  ];

  const downloadCounts = {
    "Simpltask-Releases": 1692,
    "SimplNote-Releases": 880,
    "SimplPlayer-Releases": 841,
    "Pidjmail-Releases": 180,
    "SimplPDF-Releases": 0,
    "Wave": 10,
    "DesktopCopy-Releases": 0,
    "SimplClip-Releases": 6,
    "SimplPass-Releases": 3
  };

  function formatNumber(n, lang) {
    return new Intl.NumberFormat(lang === "en" ? "en-US" : "ru-RU").format(n);
  }

  function pluralizeRuDownloads(n) {
    const abs = Math.abs(n) % 100;
    const mod10 = abs % 10;
    if (abs > 10 && abs < 20) return "скачиваний";
    if (mod10 === 1) return "скачивание";
    if (mod10 >= 2 && mod10 <= 4) return "скачивания";
    return "скачиваний";
  }

  function formatDownloadPhrase(n, lang) {
    const num = formatNumber(n, lang);
    if (lang === "en") {
      return `${num} ${n === 1 ? "download" : "downloads"}`;
    }
    return `${num} ${pluralizeRuDownloads(n)}`;
  }

  function renderDownloadStats() {
    const lang = root.lang === "en" ? "en" : "ru";

    /* Update catalog rows & sort descending */
    if (catalogGrid) {
      const rows = Array.from(catalogGrid.querySelectorAll(".catalog-row"));
      rows.forEach((row) => {
        const repo = row.dataset.repo;
        if (repo && typeof downloadCounts[repo] === "number") {
          const count = downloadCounts[repo];
          row.dataset.downloads = String(count);
          const fullSlot = row.querySelector("[data-dl-full]");
          if (fullSlot) {
            const word = lang === "en"
              ? (count === 1 ? "download" : "downloads")
              : pluralizeRuDownloads(count);
            fullSlot.innerHTML = `<strong>${formatNumber(count, lang)}</strong> ${word}`;
          }
        }
      });

      rows.sort((a, b) => Number(b.dataset.downloads || 0) - Number(a.dataset.downloads || 0));
      rows.forEach((row) => catalogGrid.appendChild(row));
    }

    /* Update flagship inline download labels */
    document.querySelectorAll("[data-repo] [data-dl-label]").forEach((label) => {
      const parent = label.closest("[data-repo]");
      const repo = parent?.dataset.repo;
      if (repo && typeof downloadCounts[repo] === "number") {
        const count = downloadCounts[repo];
        parent.dataset.downloads = String(count);
        label.textContent = formatDownloadPhrase(count, lang);
      }
    });

    /* Update hero total */
    const total = trackedRepos.reduce((sum, repo) => sum + (downloadCounts[repo] || 0), 0);
    if (totalRu) totalRu.textContent = formatNumber(total, "ru");
    if (totalWordRu) totalWordRu.textContent = pluralizeRuDownloads(total);
    if (totalEn) totalEn.textContent = formatNumber(total, "en");
  }

  async function refreshGitHubDownloads() {
    try {
      const cachedRaw = sessionStorage.getItem(dlCacheKey);
      if (cachedRaw) {
        const cached = JSON.parse(cachedRaw);
        if (cached && cached.ts && Date.now() - cached.ts < dlCacheTtlMs && cached.counts) {
          Object.assign(downloadCounts, cached.counts);
          renderDownloadStats();
          return;
        }
      }
    } catch {
      // Ignore storage errors
    }

    const updated = {};
    await Promise.all(
      trackedRepos.map(async (repo) => {
        try {
          const res = await fetch(`https://api.github.com/repos/AdamAnomatik/${repo}/releases?per_page=100`, {
            headers: { Accept: "application/vnd.github+json" }
          });
          if (!res.ok) return;
          const releases = await res.json();
          if (!Array.isArray(releases)) return;
          let sum = 0;
          releases.forEach((rel) => {
            if (!Array.isArray(rel.assets)) return;
            rel.assets.forEach((asset) => {
              if (/\.(exe|msi|zip|msix)$/i.test(asset.name || "")) {
                sum += Number(asset.download_count || 0);
              }
            });
          });
          updated[repo] = sum;
        } catch {
          // Keep verified fallback
        }
      })
    );

    if (Object.keys(updated).length > 0) {
      Object.assign(downloadCounts, updated);
      renderDownloadStats();
      try {
        sessionStorage.setItem(dlCacheKey, JSON.stringify({ ts: Date.now(), counts: downloadCounts }));
      } catch {
        // Ignore storage errors
      }
    }
  }

  function applyLanguage(language) {
    const active = language === "en" ? "en" : "ru";

    document.querySelectorAll("[data-lang]").forEach((element) => {
      element.hidden = element.dataset.lang !== active;
    });

    document.querySelectorAll("[data-lang-button]").forEach((element) => {
      element.hidden = element.dataset.langButton !== active;
    });

    root.lang = active;
    contactCloseButton?.setAttribute("aria-label", active === "en" ? "Close" : "Закрыть");
    contactButton?.setAttribute("aria-label", active === "en" ? "Contact" : "Контакты");
    supportCloseButton?.setAttribute("aria-label", active === "en" ? "Close" : "Закрыть");
    previewCloseButton?.setAttribute("aria-label", active === "en" ? "Close" : "Закрыть");
    supportButton?.setAttribute("aria-label", active === "en" ? "Donate" : "Поддержать");
    langButton?.setAttribute("aria-label", active === "en" ? "Switch language" : "Переключить язык");

    if (active === "en") {
      document.title = "EmDiSoftware — free local Windows applications";
      document.querySelector('meta[name="description"]')?.setAttribute(
        "content",
        "Free local Windows applications by EmDiSoftware: SimplPDF, Simpltask, SimplNote, SimplPlayer, Pidjmail, Wave, DesktopCopy, SimplClip, SimplPass, SimplPage, and SimplDisk."
      );
    } else {
      document.title = "EmDiSoftware — бесплатные локальные приложения для Windows";
      document.querySelector('meta[name="description"]')?.setAttribute(
        "content",
        "Бесплатные локальные приложения EmDiSoftware для Windows: SimplPDF, Simpltask, SimplNote, SimplPlayer, Pidjmail, Wave, Копия, SimplClip, SimplPass, SimplPage и SimplDisk."
      );
    }

    renderDownloadStats();

    try {
      localStorage.setItem(storageKey, active);
    } catch {
      // The site remains functional without browser storage.
    }
  }

  let initialLanguage = "ru";

  try {
    const saved = localStorage.getItem(storageKey);
    if (saved === "ru" || saved === "en") {
      initialLanguage = saved;
    } else if (navigator.language.toLowerCase().startsWith("en")) {
      initialLanguage = "en";
    }
  } catch {
    // Russian remains the default language.
  }

  applyLanguage(initialLanguage);
  refreshGitHubDownloads();

  langButton?.addEventListener("click", () => {
    applyLanguage(root.lang === "ru" ? "en" : "ru");
  });

  contactButton?.addEventListener("click", () => {
    contactDialog?.showModal();
  });

  contactCloseButton?.addEventListener("click", () => {
    contactDialog?.close();
  });

  contactDialog?.addEventListener("click", (event) => {
    if (event.target === contactDialog) {
      contactDialog.close();
    }
  });

  let copyResetTimer = null;
  contactCopyButton?.addEventListener("click", async () => {
    const email = contactCopyButton.dataset.copyEmail || "edmisoftware@gmail.com";
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(email);
      } else {
        const tmp = document.createElement("textarea");
        tmp.value = email;
        tmp.setAttribute("readonly", "");
        tmp.style.position = "fixed";
        tmp.style.opacity = "0";
        document.body.appendChild(tmp);
        tmp.select();
        document.execCommand("copy");
        document.body.removeChild(tmp);
      }
      const isEn = root.lang === "en";
      const doneSpan = contactCopyButton.querySelector('[data-copy-label="done"]');
      const idleSpans = contactCopyButton.querySelectorAll('[data-copy-label="idle"]');
      if (doneSpan) {
        doneSpan.textContent = isEn ? "Copied" : "Скопировано";
        doneSpan.hidden = false;
      }
      idleSpans.forEach((s) => { s.hidden = true; });
      contactCopyButton.classList.add("is-copied");
      clearTimeout(copyResetTimer);
      copyResetTimer = setTimeout(() => {
        if (doneSpan) doneSpan.hidden = true;
        idleSpans.forEach((s) => {
          s.hidden = s.dataset.lang !== (root.lang === "en" ? "en" : "ru");
        });
        contactCopyButton.classList.remove("is-copied");
      }, 2000);
    } catch {
      // Ignore clipboard failures
    }
  });

  supportButton?.addEventListener("click", () => {
    supportDialog?.showModal();
  });

  supportCloseButton?.addEventListener("click", () => {
    supportDialog?.close();
  });

  supportDialog?.addEventListener("click", (event) => {
    if (event.target === supportDialog) {
      supportDialog.close();
    }
  });

  previewTriggers.forEach((trigger) => {
    trigger.addEventListener("click", () => {
      if (!previewDialog || !previewBody) return;
      const isEn = root.lang === "en";
      const src = isEn ? trigger.dataset.previewEn : trigger.dataset.previewRu;
      const title = trigger.dataset.previewTitle || "Preview";
      const visibleImg = trigger.querySelector(`img[data-lang="${isEn ? "en" : "ru"}"]`) || trigger.querySelector("img");
      let img = previewBody.querySelector("img");
      if (!img) {
        img = document.createElement("img");
        previewBody.appendChild(img);
      }
      img.src = src || "";
      img.alt = visibleImg?.alt || title;
      if (previewTitle) {
        previewTitle.textContent = title;
      }
      previewDialog.showModal();
    });
  });

  previewCloseButton?.addEventListener("click", () => {
    previewDialog?.close();
  });

  previewDialog?.addEventListener("click", (event) => {
    if (event.target === previewDialog) {
      previewDialog.close();
    }
  });

  filterTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const target = tab.dataset.filter || "all";
      filterTabs.forEach((item) => {
        item.setAttribute("aria-pressed", item === tab ? "true" : "false");
      });
      const rows = Array.from(document.querySelectorAll(".catalog-row[data-status]"));
      let idx = 0;
      rows.forEach((row) => {
        const match = target === "all" || row.dataset.status === target;
        row.hidden = !match;
        row.classList.remove("is-entering");
        if (match) {
          row.style.animationDelay = `${Math.min(idx * 18, 110)}ms`;
          void row.offsetWidth;
          row.classList.add("is-entering");
          idx += 1;
        }
      });
    });
  });
})();
