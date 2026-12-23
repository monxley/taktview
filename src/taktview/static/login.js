function $(id) {
  return document.getElementById(id);
}

$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("login-status").textContent = "";
  const response = await fetch("/api/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username: $("username").value,
      password: $("password").value,
    }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    $("login-status").textContent = payload.detail || "Invalid username or password";
    return;
  }
  window.location.href = payload.must_change_password ? "/change-password" : "/";
});
