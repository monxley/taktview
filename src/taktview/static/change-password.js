function $(id) {
  return document.getElementById(id);
}

function csrfToken() {
  const match = document.cookie.split("; ").find((part) => part.startsWith("taktview_csrf="));
  return match ? decodeURIComponent(match.split("=")[1]) : "";
}

$("change-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("change-status").textContent = "";
  const response = await fetch("/api/auth/change-password", {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": csrfToken(),
    },
    body: JSON.stringify({
      current_password: $("current-password").value,
      new_password: $("new-password").value,
      confirm_password: $("confirm-password").value,
      new_username: $("new-username").value,
    }),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    $("change-status").textContent = payload.detail || "Could not save the new password.";
    return;
  }
  window.location.href = "/";
});
