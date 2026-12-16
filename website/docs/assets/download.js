// The download buttons (index.md, start/install.md and their English pages): the button for this device comes
// first and large, the others stay below it, smaller. The top button of the home page (data-download-hero)
// downloads this device's app at once. Without JavaScript, or on a device it cannot tell, every button stays
// as it is. The desktop links use names without the version, which GitHub serves from the latest release
// (apps/desktop/scripts/release-desktop.sh uploads them).
(function () {
  function detect() {
    var ua = navigator.userAgent || "";
    var platform =
      (navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || "";
    if (/android/i.test(ua)) return "android";
    if (/iPhone|iPad|iPod/.test(ua)) return "ios";
    // iPadOS Safari says it is a Mac: a Mac has no touch screen.
    if (/Mac/i.test(platform) || /Macintosh/.test(ua)) {
      return navigator.maxTouchPoints > 1 ? "ios" : "mac";
    }
    if (/Win/i.test(platform) || /Windows/.test(ua)) return "windows";
    return null;
  }

  function arrange() {
    var os = detect();
    if (!os) return;
    var boxes = document.querySelectorAll(".download");
    var main = null;
    boxes.forEach(function (box) {
      var buttons = box.querySelectorAll("a[data-os]");
      var mine = box.querySelector('a[data-os="' + os + '"]');
      if (!mine) return;
      main = main || mine;
      if (box.classList.contains("download--detected")) return; // arranged already
      box.classList.add("download--detected");
      var others = document.createElement("div");
      others.className = "download-others";
      buttons.forEach(function (button) {
        if (button === mine) return;
        button.classList.remove("md-button--primary");
        others.appendChild(button);
      });
      mine.classList.add("md-button--primary", "download-main");
      box.insertBefore(mine, box.firstChild);
      var label = box.getAttribute("data-others-label");
      if (label && others.children.length) {
        var caption = document.createElement("p");
        caption.className = "download-others-label";
        caption.textContent = label;
        mine.insertAdjacentElement("afterend", caption);
        caption.insertAdjacentElement("afterend", others);
      } else {
        mine.insertAdjacentElement("afterend", others);
      }
      // The paragraph Markdown put the buttons in is empty now.
      box.querySelectorAll("p").forEach(function (p) {
        if (!p.children.length && !p.textContent.trim()) p.remove();
      });
    });
    if (!main) return;
    document.querySelectorAll("a[data-download-hero]").forEach(function (hero) {
      hero.href = main.href;
      hero.innerHTML = main.innerHTML;
    });
  }

  // Material's instant navigation swaps pages without a reload: document$ fires on each one.
  if (window.document$ && typeof window.document$.subscribe === "function") {
    window.document$.subscribe(arrange);
  } else if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", arrange);
  } else {
    arrange();
  }
})();
