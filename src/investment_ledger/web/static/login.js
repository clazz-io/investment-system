(function () {
  "use strict";
  var form = document.getElementById("login-form");
  if (!form) return;
  var errorBox = document.getElementById("login-error");
  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var token = document.getElementById("token").value;
    errorBox.hidden = true;
    fetch("/api/v1/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: token })
    }).then(function (response) {
      if (response.ok) {
        window.location.href = "/";
        return;
      }
      return response.json().then(function (payload) {
        errorBox.textContent = "登录失败：" + (payload.detail || payload.code || "未知错误");
        errorBox.hidden = false;
      });
    }).catch(function () {
      errorBox.textContent = "网络错误，请重试";
      errorBox.hidden = false;
    });
  });
})();
