// My EldVatten Settings forms, including the password-change dialog.

const passwordChangeModal =
    document.getElementById(
        "password-change-modal"
    );

const openPasswordModalButton =
    document.getElementById(
        "open-password-modal-button"
    );

const closePasswordModalControls =
    document.querySelectorAll(
        "[data-close-password-modal]"
    );


function passwordModalDialog() {
    if (!passwordChangeModal) {
        return null;
    }

    return passwordChangeModal.querySelector(
        ".settings-modal-dialog"
    );
}


function focusableElements(container) {
    return [
        ...container.querySelectorAll(
            "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])"
        ),
    ].filter(
        (element) =>
            element.getClientRects().length > 0
    );
}


function trapFocus(container, event) {
    if (event.key !== "Tab") {
        return;
    }

    const items = focusableElements(container);

    if (!items.length) {
        return;
    }

    const first = items[0];
    const last = items[items.length - 1];

    if (
        event.shiftKey
        && document.activeElement === first
    ) {
        event.preventDefault();
        last.focus();
        return;
    }

    if (
        !event.shiftKey
        && document.activeElement === last
    ) {
        event.preventDefault();
        first.focus();
    }
}


function openPasswordModal() {
    if (!passwordChangeModal) {
        return;
    }

    passwordChangeModal.classList.add(
        "open"
    );

    passwordChangeModal.setAttribute(
        "aria-hidden",
        "false"
    );

    const firstInput =
        passwordChangeModal.querySelector(
            "input"
        );

    if (firstInput) {
        firstInput.focus();
    }
}


function closePasswordModal() {
    if (!passwordChangeModal) {
        return;
    }

    passwordChangeModal.classList.remove(
        "open"
    );

    passwordChangeModal.setAttribute(
        "aria-hidden",
        "true"
    );

    if (openPasswordModalButton) {
        openPasswordModalButton.focus();
    }
}


if (openPasswordModalButton) {
    openPasswordModalButton.addEventListener(
        "click",
        openPasswordModal
    );
}


for (
    const control
    of closePasswordModalControls
) {
    control.addEventListener(
        "click",
        closePasswordModal
    );
}


document.addEventListener(
    "keydown",
    event => {
        if (
            !passwordChangeModal
            || !passwordChangeModal.classList
                .contains("open")
        ) {
            return;
        }

        if (event.key === "Escape") {
            closePasswordModal();
            return;
        }

        const dialog = passwordModalDialog();

        if (dialog) {
            trapFocus(dialog, event);
        }
    }
);


if (
    passwordChangeModal
    && passwordChangeModal.classList
        .contains("open")
) {
    const firstInput =
        passwordChangeModal.querySelector(
            "input"
        );

    if (firstInput) {
        firstInput.focus();
    }
}


const notificationPreferenceForm =
    document.getElementById(
        "notification-preference-form"
    );

const notificationPreferenceCategories =
    document.getElementById(
        "notification-preference-categories"
    );

const notificationPreferenceReason =
    document.getElementById(
        "notification-preference-reason"
    );

const notificationPreferenceStatus =
    document.getElementById(
        "notification-preference-status"
    );


function categoryUnavailableReason() {
    const masterSwitch =
        notificationPreferenceForm
        && notificationPreferenceForm.querySelector(
            "[name='push_enabled']"
        );

    const deviceOn =
        window.eldvattenDevicePushEnabled === true;

    const pushOn =
        Boolean(
            masterSwitch
            && masterSwitch.checked
        );

    if (!deviceOn && !pushOn) {
        return (
            "Enable this device and turn on "
            + "Push Notifications to choose categories."
        );
    }

    if (!deviceOn) {
        return (
            "Enable this device to choose which "
            + "updates can send a push."
        );
    }

    if (!pushOn) {
        return (
            "Turn on Push Notifications "
            + "to choose categories."
        );
    }

    return "";
}


function categorySwitches() {
    if (!notificationPreferenceCategories) {
        return [];
    }

    return [
        ...notificationPreferenceCategories.querySelectorAll(
            "input[type='checkbox']"
        ),
    ];
}


function syncCategoryAvailability() {
    if (
        !notificationPreferenceForm
        || !notificationPreferenceCategories
    ) {
        return;
    }

    const reason = categoryUnavailableReason();
    const available = reason === "";

    notificationPreferenceCategories.classList.toggle(
        "is-unavailable",
        !available
    );

    notificationPreferenceCategories.setAttribute(
        "aria-disabled",
        available ? "false" : "true"
    );

    categorySwitches().forEach(
        (input) => {
            input.disabled = !available;

            if (available) {
                input.removeAttribute(
                    "aria-describedby"
                );
            } else {
                input.setAttribute(
                    "aria-describedby",
                    "notification-preference-reason"
                );
            }
        }
    );

    if (notificationPreferenceReason) {
        notificationPreferenceReason.textContent = reason;
        notificationPreferenceReason.hidden = available;
    }
}


function showPreferenceStatus(message) {
    if (!notificationPreferenceStatus) {
        return;
    }

    notificationPreferenceStatus.textContent = message;
    notificationPreferenceStatus.hidden = false;
}


async function saveNotificationPreferences() {
    if (!notificationPreferenceForm) {
        return;
    }

    const switches = categorySwitches();
    const disabledStates = switches.map(
        (input) => input.disabled
    );

    // Disabled checkboxes are omitted from FormData.
    switches.forEach(
        (input) => {
            input.disabled = false;
        }
    );

    const body = new FormData(
        notificationPreferenceForm
    );

    switches.forEach(
        (input, index) => {
            input.disabled = disabledStates[index];
        }
    );

    const response = await fetch(
        notificationPreferenceForm.action,
        {
            method: "POST",
            credentials: "same-origin",
            headers: {
                "X-Requested-With": "XMLHttpRequest",
            },
            body,
        }
    );

    if (!response.ok) {
        throw new Error(
            "Could not save notification settings."
        );
    }

    showPreferenceStatus("Saved.");
}


if (notificationPreferenceForm) {
    notificationPreferenceForm.addEventListener(
        "change",
        event => {
            const field = event.target;

            if (
                !(field instanceof HTMLInputElement)
                || field.type !== "checkbox"
            ) {
                return;
            }

            if (
                field.name !== "push_enabled"
                && notificationPreferenceCategories
                && notificationPreferenceCategories
                    .classList
                    .contains("is-unavailable")
            ) {
                field.checked = !field.checked;
                return;
            }

            syncCategoryAvailability();

            saveNotificationPreferences().catch(
                error => {
                    console.error(
                        "Could not save notification settings.",
                        error
                    );

                    showPreferenceStatus(
                        "EldVatten could not save these notification settings."
                    );
                }
            );
        }
    );

    document.addEventListener(
        "eldvatten:device-push-status",
        syncCategoryAvailability
    );

    syncCategoryAvailability();
}
