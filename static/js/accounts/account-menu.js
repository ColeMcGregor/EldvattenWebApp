
(() => {
    const menu = document.querySelector("[data-account-menu]");

    if (menu) {
        const toggle = menu.querySelector("summary");

        document.addEventListener("click", (event) => {
            if (menu.open && !menu.contains(event.target)) {
                menu.open = false;
            }
        });

        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && menu.open) {
                menu.open = false;
                toggle.focus();
            }
        });

        menu.addEventListener("focusout", (event) => {
            // Safari reports no target when a link inside is clicked.
            if (event.relatedTarget && !menu.contains(event.relatedTarget)) {
                menu.open = false;
            }
        });
    }

    async function deactivatePush(form) {
        if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
            return;
        }

        const registration = await navigator.serviceWorker.getRegistration("/");
        const subscription = registration
            && await registration.pushManager.getSubscription();

        if (!subscription) {
            return;
        }

        await fetch("/notifications/push/active/", {
            method: "POST",
            credentials: "same-origin",
            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": form.elements.csrfmiddlewaretoken.value,
            },
            body: JSON.stringify({
                endpoint: subscription.endpoint,
                active: false,
            }),
        });
    }

    let signingOut = false;

    document.querySelectorAll("form[data-sign-out]").forEach((form) => {
        form.addEventListener("submit", async (event) => {
            event.preventDefault();

            if (signingOut) {
                return;
            }
            signingOut = true;

            // Signing out must not depend on push cleanup succeeding.
            await Promise.race([
                deactivatePush(form).catch((error) => {
                    console.error("Push deactivation failed during sign out.", error);
                }),
                new Promise((resolve) => setTimeout(resolve, 2000)),
            ]);

            form.submit();
        });
    });

    window.addEventListener("pageshow", () => {
        signingOut = false;
    });
})();
