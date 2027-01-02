// Desktop account menu and the phone More sheet.

(() => {
    const moreToggle = document.querySelector("[data-mobile-more-toggle]");
    const moreMenu = document.querySelector("[data-mobile-more-menu]");

    if (moreToggle && moreMenu) {
        const closeButtons = moreMenu.querySelectorAll("[data-mobile-more-close]");

        function moreSheet() {
            return moreMenu.querySelector(".mobile-more-sheet");
        }

        function focusableElements(container) {
            return [...container.querySelectorAll(
                "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])"
            )].filter((element) => element.getClientRects().length > 0);
        }

        function trapMoreFocus(event) {
            if (event.key !== "Tab") {
                return;
            }

            const sheet = moreSheet();
            if (!sheet) {
                return;
            }

            const items = focusableElements(sheet);
            if (!items.length) {
                return;
            }

            const first = items[0];
            const last = items[items.length - 1];

            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus();
                return;
            }

            if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus();
            }
        }

        function setMoreMenu(open) {
            moreMenu.classList.toggle("open", open);
            moreMenu.hidden = !open;
            moreToggle.setAttribute("aria-expanded", open ? "true" : "false");
            document.body.style.overflow = open ? "hidden" : "";

            if (open) {
                const closeButton = moreMenu.querySelector(".mobile-more-close");
                if (closeButton) {
                    closeButton.focus();
                }
                return;
            }

            moreToggle.focus();
        }

        moreToggle.addEventListener("click", () => {
            setMoreMenu(!moreMenu.classList.contains("open"));
        });

        closeButtons.forEach((button) => {
            button.addEventListener("click", () => {
                setMoreMenu(false);
            });
        });

        document.addEventListener("keydown", (event) => {
            if (!moreMenu.classList.contains("open")) {
                return;
            }

            if (event.key === "Escape") {
                setMoreMenu(false);
                return;
            }

            trapMoreFocus(event);
        });
    }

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
