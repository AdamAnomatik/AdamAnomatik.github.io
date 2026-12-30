/* EmDiSoftware product script build v10 */
(() => {
  const key = "emdisoftware-language";
  const root = document.documentElement;
  const button = document.querySelector(".language-switch");

  const title = document.querySelector("title[data-title-en]");
  const description = document.querySelector('meta[name="description"][data-description-en]');
  const ruTitle = title?.textContent;
  const ruDescription = description?.content;

  function applyLanguage(language) {
    const active = language === "en" ? "en" : "ru";

    document.querySelectorAll("[data-lang]").forEach((element) => {
      element.hidden = element.dataset.lang !== active;
    });

    document.querySelectorAll("[data-lang-button]").forEach((element) => {
      element.hidden = element.dataset.langButton !== active;
    });

    root.lang = active;
    if (title) title.textContent = active === "en" ? title.dataset.titleEn : ruTitle;
    if (description) description.content = active === "en" ? description.dataset.descriptionEn : ruDescription;
    button?.setAttribute("aria-label", active === "en" ? "Switch language" : "Переключить язык");

    try {
      localStorage.setItem(key, active);
    } catch {
      // The page remains functional without browser storage.
    }
  }

  let language = "ru";

  try {
    const saved = localStorage.getItem(key);
    if (saved === "ru" || saved === "en") {
      language = saved;
    } else if (navigator.language.toLowerCase().startsWith("en")) {
      language = "en";
    }
  } catch {
    // Russian remains the default language.
  }

  applyLanguage(language);

  button?.addEventListener("click", () => {
    applyLanguage(root.lang === "ru" ? "en" : "ru");
  });
})();
