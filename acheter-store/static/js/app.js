// Success messages close after 4s; warnings stay until dismissed
document.addEventListener('DOMContentLoaded', () => {
  document.querySelectorAll('.toast-success').forEach(t => {
    setTimeout(() => t.remove(), 4000);
  });
});
