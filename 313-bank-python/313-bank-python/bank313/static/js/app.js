// Small enhancements only. Every page works without JavaScript.
(function () {
  "use strict";

  document.querySelectorAll("[data-toggle-theme]").forEach(function (button) {
    button.addEventListener("click", function () {
      var next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
      document.documentElement.setAttribute("data-theme", next);
      try { localStorage.setItem("theme", next); } catch (e) { /* ignore */ }
    });
  });

  document.querySelectorAll("[data-toggle-menu]").forEach(function (button) {
    button.addEventListener("click", function () {
      document.body.classList.toggle("menu-open");
    });
  });

  // Stop accidental double clicks. (The server also refuses to send money twice.)
  document.querySelectorAll("form").forEach(function (form) {
    form.addEventListener("submit", function () {
      form.querySelectorAll("button[type=submit]").forEach(function (button) {
        setTimeout(function () { button.disabled = true; }, 0);
      });
    });
  });
})();
