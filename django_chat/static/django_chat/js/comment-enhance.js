(() => {
  // ---- Styled delete confirmation ----------------------------------------
  // The bundled ajaxcomments.js confirms an author delete with the browser's
  // native window.confirm(). Swap that for the site-styled <dialog>: intercept
  // the delete-link click in the capture phase (before ajaxcomments.js's
  // body-level handler), show our dialog, and on confirm replay the click with
  // window.confirm forced true so the script's tested delete + DOM removal run
  // unchanged. Wired before the form-validation early return below so it works
  // even when the post form is absent (e.g. comments closed but author can
  // still delete). Without JS there is no delete action at all, so no fallback
  // is needed here.
  const deleteDialog = document.getElementById("comment-delete-dialog");
  if (deleteDialog && typeof deleteDialog.showModal === "function") {
    let pendingLink = null;
    let replaying = false;

    document.addEventListener(
      "click",
      (event) => {
        const link = event.target.closest?.(".comment-delete-link");
        if (!link || replaying) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        pendingLink = link;
        deleteDialog.showModal();
      },
      true,
    );

    deleteDialog.addEventListener("close", () => {
      pendingLink = null;
    });

    deleteDialog
      .querySelector("[data-confirm-cancel]")
      ?.addEventListener("click", () => deleteDialog.close());

    deleteDialog
      .querySelector("[data-confirm-delete]")
      ?.addEventListener("click", () => {
        const link = pendingLink;
        deleteDialog.close();
        if (!link) return;
        const originalConfirm = window.confirm;
        window.confirm = () => true;
        replaying = true;
        try {
          link.click();
        } finally {
          replaying = false;
          window.confirm = originalConfirm;
        }
      });

    // Click on the backdrop (the dialog element itself, outside the card) closes.
    deleteDialog.addEventListener("click", (event) => {
      if (event.target === deleteDialog) deleteDialog.close();
    });
  }

  // Progressive enhancement for the comment form's validation UX.
  //
  // Without JS the native `required` / `type="email"` constraints gate the
  // submit with the browser's own validation bubble — that is the no-JS
  // fallback, so an empty comment can never be posted either way.
  //
  // With JS we suppress that unstyled bubble (`novalidate`) and instead render
  // the browser's *own* localized validation text (`field.validationMessage`)
  // into the site's styled `.js-errors` markup — same span ajaxcomments.js
  // uses, so the `.comment-field:has(.js-errors)` red-border rule applies too.
  // We intercept submit in the capture phase BEFORE ajaxcomments.js (loaded
  // after us) so an invalid form never fires an AJAX request.
  const forms = document.querySelectorAll("form.js-comments-form");
  if (!forms.length) return;

  forms.forEach((form) => form.setAttribute("novalidate", ""));

  // Field- and constraint-specific copy, so the message names what is wrong in
  // this field ("Please enter your name.") instead of the browser's generic
  // "Please fill out this field." Keyed by the form field name, then by the
  // ValidityState flag; the browser's own `validationMessage` is the fallback
  // for any constraint we do not override.
  const MESSAGES = {
    name: { valueMissing: "Please enter your name." },
    email: {
      valueMissing: "Please enter your email address.",
      typeMismatch: "Please enter a valid email address.",
    },
    comment: { valueMissing: "Please enter your comment." },
  };

  const messageFor = (field) => {
    const map = MESSAGES[field.name];
    if (map) {
      for (const flag of Object.keys(map)) {
        if (field.validity[flag]) return map[flag];
      }
    }
    return field.validationMessage;
  };

  const clearError = (field) => {
    field.removeAttribute("aria-invalid");
    field.removeAttribute("aria-describedby");
    const next = field.nextElementSibling;
    if (next && next.classList.contains("js-errors")) next.remove();
  };

  const showError = (field) => {
    clearError(field);
    const span = document.createElement("span");
    span.className = "js-errors";
    span.id = `${field.id}-error`;
    span.textContent = messageFor(field);
    field.insertAdjacentElement("afterend", span);
    // Screen readers read the message together with the focused field.
    field.setAttribute("aria-invalid", "true");
    field.setAttribute("aria-describedby", span.id);
  };

  // When the request itself fails, ajaxcomments.js would alert "Internal CMS
  // error". Cancel that and say in the form what happened to the text. The
  // comment may have been saved although the answer never arrived, so do not
  // simply ask for another try: that would post it twice.
  const clearFailure = (form) => form.querySelector(".comment-failure")?.remove();

  window.addEventListener("cast:comments:error", (event) => {
    const form = event.detail?.form;
    if (!(form instanceof HTMLFormElement)) return;
    event.preventDefault();
    clearFailure(form);
    const message = document.createElement("p");
    message.className = "js-errors comment-failure";
    message.setAttribute("role", "alert");
    message.textContent =
      "We could not confirm that your comment was sent. Your text is still here. " +
      "Open this page in a new tab and check whether the comment is already there before you send it again.";
    form.append(message);
  });

  const validatableFields = (form) =>
    Array.from(form.elements).filter((el) => el.willValidate && el.type !== "hidden");

  document.addEventListener(
    "submit",
    (event) => {
      const form = event.target;
      if (!(form instanceof HTMLFormElement)) return;
      if (!form.matches("form.js-comments-form")) return;

      const fields = validatableFields(form);
      const invalid = fields.filter((el) => !el.checkValidity());

      // Refresh messages on the fields the user already corrected too.
      fields.forEach(clearError);
      clearFailure(form);

      if (invalid.length) {
        // Stop ajaxcomments.js (also a capture-phase listener, registered
        // after us) from posting an invalid form.
        event.preventDefault();
        event.stopImmediatePropagation();
        invalid.forEach(showError);
        invalid[0].focus();
      }
    },
    true,
  );

  // Drop a field's error as soon as it becomes valid again while typing.
  forms.forEach((form) => {
    form.addEventListener("input", (event) => {
      const field = event.target;
      if (field && field.willValidate && field.checkValidity()) clearError(field);
    });
  });
})();
