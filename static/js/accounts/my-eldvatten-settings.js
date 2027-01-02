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
            event.key === "Escape"
            && passwordChangeModal
            && passwordChangeModal.classList
                .contains("open")
        ) {
            closePasswordModal();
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

    const response = await fetch(
        notificationPreferenceForm.action,
        {
            method: "POST",
            credentials: "same-origin",
            headers: {
                "X-Requested-With": "XMLHttpRequest",
            },
            body: new FormData(
                notificationPreferenceForm
            ),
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