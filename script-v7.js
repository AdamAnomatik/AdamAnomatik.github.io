/* EmDiSoftware main script build v15 */
(() => {
  const storageKey = "emdisoftware-language";
  const dlCacheKey = "emdisoftware-gh-downloads-v1";
  const dlCacheTtlMs = 15 * 60 * 1000;

  const root = document.documentElement;
  const langButton = document.querySelector(".language-switch");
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
  const registerTbody = document.getElementById("register-tbody");
  const totalDownloadsEl = document.getElementById("total-downloads");

  const trackedRepos = [
    "Simpltask-Releases",
    "SimplNote-Releases",
    "SimplPlayer-Releases",
    "Pidjmail-Releases",
    "Wave",
    "SimplClip-Releases",
    "SimplPass-Releases"
  ];

  const downloadCounts = {
    "Simpltask-Releases": 1692,
    "SimplNote-Releases": 880,
    "SimplPlayer-Releases": 841,
    "Pidjmail-Releases": 153,
    "Wave": 10,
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

    /* Update catalog cards & sort descending */
    if (catalogGrid) {
      const cards = Array.from(catalogGrid.querySelectorAll(".app-coupon"));
      cards.forEach((card) => {
        const repo = card.dataset.repo;
        if (repo && typeof downloadCounts[repo] === "number") {
          const count = downloadCounts[repo];
          card.dataset.downloads = String(count);
          const fullSlot = card.querySelector("[data-dl-full]");
          if (fullSlot) {
            const word = lang === "en"
              ? (count === 1 ? "download" : "downloads")
              : pluralizeRuDownloads(count);
            fullSlot.innerHTML = `<strong>${formatNumber(count, lang)}</strong> ${word}`;
          }
        }
      });

      cards.sort((a, b) => Number(b.dataset.downloads || 0) - Number(a.dataset.downloads || 0));
      cards.forEach((card) => catalogGrid.appendChild(card));
    }

    /* Update flagship inline download labels */
    document.querySelectorAll(".coupon[data-repo]").forEach((card) => {
      const repo = card.dataset.repo;
      if (repo && typeof downloadCounts[repo] === "number") {
        const count = downloadCounts[repo];
        card.dataset.downloads = String(count);
        const label = card.querySelector("[data-dl-label]");
        if (label) {
          label.textContent = formatDownloadPhrase(count, lang);
        }
      }
    });

    /* Update release register table & sort descending */
    if (registerTbody) {
      const rows = Array.from(registerTbody.querySelectorAll("tr[data-repo]"));
      rows.forEach((row) => {
        const repo = row.dataset.repo;
        if (repo && typeof downloadCounts[repo] === "number") {
          const count = downloadCounts[repo];
          row.dataset.downloads = String(count);
          const cell = row.querySelector("[data-dl-short]");
          if (cell) {
            cell.textContent = formatNumber(count, lang);
          }
        }
      });

      rows.sort((a, b) => Number(b.dataset.downloads || 0) - Number(a.dataset.downloads || 0));
      rows.forEach((row) => registerTbody.appendChild(row));
    }

    /* Update studio total */
    if (totalDownloadsEl) {
      const total = trackedRepos.reduce((sum, repo) => sum + (downloadCounts[repo] || 0), 0);
      totalDownloadsEl.textContent = formatNumber(total, lang);
    }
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
          // Keep verified fallback count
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
    supportCloseButton?.setAttribute("aria-label", active === "en" ? "Close" : "Закрыть");
    previewCloseButton?.setAttribute("aria-label", active === "en" ? "Close" : "Закрыть");
    supportButton?.setAttribute("aria-label", active === "en" ? "Donate" : "Поддержать");
    langButton?.setAttribute("aria-label", active === "en" ? "Switch language" : "Переключить язык");

    if (active === "en") {
      document.title = "EmDiSoftware — small Windows applications";
      document.querySelector('meta[name="description"]')?.setAttribute(
        "content",
        "EmDiSoftware provides compact Windows applications: Wave, Pidjmail, Simpltask, SimplNote, SimplPlayer, SimplPage, SimplClip, SimplPass, and SimplDisk."
      );
    } else {
      document.title = "EmDiSoftware — маленькие приложения для Windows";
      document.querySelector('meta[name="description"]')?.setAttribute(
        "content",
        "EmDiSoftware предоставляет компактные приложения для Windows: Wave, Pidjmail, Simpltask, SimplNote, SimplPlayer, SimplPage, SimplClip, SimplPass и SimplDisk."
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

  /* Support dialog */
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

  /* Screenshot inspection lightbox */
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

  /* Catalog filter tabs */
  filterTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const target = tab.dataset.filter || "all";
      filterTabs.forEach((item) => {
        item.setAttribute("aria-pressed", item === tab ? "true" : "false");
      });
      const cards = Array.from(document.querySelectorAll(".app-coupon[data-status]"));
      let idx = 0;
      cards.forEach((card) => {
        const match = target === "all" || card.dataset.status === target;
        card.hidden = !match;
        card.classList.remove("is-entering");
        if (match) {
          card.style.animationDelay = `${Math.min(idx * 20, 120)}ms`;
          void card.offsetWidth;
          card.classList.add("is-entering");
          idx += 1;
        }
      });
    });
  });
})();
