document.documentElement.classList.add("js");
document.querySelectorAll("[data-auto-submit]").forEach(input => {
    input.addEventListener("change", () => {
        if (input.value && input.checkValidity()) input.form.requestSubmit();
    });
});
document.querySelectorAll("form[data-confirm]").forEach(form => {
    form.addEventListener("submit", event => {
        if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
});
