document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".toggle-password").forEach((button) => {
    button.addEventListener("click", () => {
      const targetId = button.getAttribute("data-target");
      const input = document.getElementById(targetId);
      const icon = button.querySelector("i");

      if (input.type === "password") {
        input.type = "text";
        icon.classList.replace("bi-eye", "bi-eye-slash");
      } else {
        input.type = "password";
        icon.classList.replace("bi-eye-slash", "bi-eye");
      }
    });
  });

  const registerForm = document.getElementById("registerForm");
  if (registerForm) {
    const password = document.getElementById("password");
    const confirmPassword = document.getElementById("confirm_password");
    const matchError = document.getElementById("passwordMatchError");

    registerForm.addEventListener("submit", (e) => {
      if (password.value !== confirmPassword.value) {
        e.preventDefault();
        matchError.classList.remove("d-none");
        confirmPassword.classList.add("is-invalid");
      } else {
        matchError.classList.add("d-none");
        confirmPassword.classList.remove("is-invalid");
      }
    });
  }
});