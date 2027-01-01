try {
  var t = localStorage.getItem("unsql-theme") || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
  document.documentElement.dataset.theme = t === "light" ? "light" : "dark";
} catch (e) {}
