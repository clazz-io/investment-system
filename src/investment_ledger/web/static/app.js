/* Minimal console behavior: keyboard shortcuts (g d -> dashboard, g p -> data). */
(function () {
  "use strict";
  var pending = "";
  document.addEventListener("keydown", function (event) {
    if (event.target.tagName === "INPUT" || event.target.tagName === "TEXTAREA") return;
    pending = (pending + event.key).slice(-2);
    if (pending === "gd") window.location.href = "/";
    if (pending === "gp") window.location.href = "/data";
  });
})();
