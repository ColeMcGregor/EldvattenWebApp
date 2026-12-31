import type { Locator, Page } from '@playwright/test';
import { test, expect, ANONYMOUS, button, expectLoginRedirect, link } from './helpers';

const PROFILE_URL = '/accounts/my-eldvatten/';
const SETTINGS_URL = `${PROFILE_URL}?section=settings`;

const menu = (page: Page) => page.locator('[data-account-menu]');
const toggle = (page: Page) => menu(page).locator('summary');
const footer = (page: Page) => page.locator('.app-left-rail-footer');

async function signOut(page: Page, control: Locator) {
  await control.click();
  await expect(page).toHaveURL('/');
  await expectLoginRedirect(page, PROFILE_URL);
}

test.describe('Account menu and sign out', () => {
  // Signing out would end the shared session, so each test signs in separately.
  // Playwright's WebKit is unstable when the settings page registers a service worker.
  test.use({ storageState: ANONYMOUS, serviceWorkers: 'block' });

  test.beforeEach(async ({ page }) => {
    await page.goto('/accounts/login/');
    await page.getByLabel('Username').fill('testuser02');
    await page.getByLabel('Password').fill(process.env.E2E_TESTUSER02_PASSWORD!);
    await button(page, 'Login').click();
    // The URL changes before styles and scripts are ready, so wait for the full load.
    await page.waitForURL(/\/tavern\/main\/$/, { waitUntil: 'load', timeout: 15_000 });
  });

  test('The account menu works with a keyboard and mouse', async ({ page }) => {
    await expect(link(menu(page), 'Settings')).toBeHidden();

    await toggle(page).focus();
    await page.keyboard.press('Enter');
    await expect(link(menu(page), 'My Profile')).toBeVisible();
    await page.keyboard.press('Escape');
    await expect(link(menu(page), 'My Profile')).toBeHidden();
    await expect(toggle(page)).toBeFocused();

    await toggle(page).click();
    await page.mouse.click(5, 300);
    await expect(link(menu(page), 'Settings')).toBeHidden();

    await toggle(page).click();
    await link(menu(page), 'Settings').click();
    await expect(page).toHaveURL(SETTINGS_URL);
  });

  test('Sign out from the account menu', async ({ page }) => {
    await toggle(page).click();
    await signOut(page, button(menu(page), 'Sign Out'));
  });

  test('Sign out from the navigation footer', async ({ page }) => {
    const box = await button(footer(page), 'Sign Out').boundingBox();
    expect(box!.height).toBeGreaterThanOrEqual(24);
    await signOut(page, button(footer(page), 'Sign Out'));
  });

  test('Signing out turns off push notifications for this browser', async ({ page }) => {
    await page.goto(SETTINGS_URL);
    // Stand in for a push subscription so every browser runs this path.
    await page.evaluate(() => {
      const registration = {
        pushManager: { getSubscription: async () => ({ endpoint: 'https://example.invalid/sign-out' }) },
      };
      (window as any).PushManager ??= function () {};
      Object.defineProperty(navigator, 'serviceWorker', {
        configurable: true,
        value: { getRegistration: async () => registration },
      });
    });

    const sent: unknown[] = [];
    await page.route('**/notifications/push/active/', async (route) => {
      sent.push(route.request().postDataJSON());
      await route.fulfill({ json: { success: true } });
    });

    await signOut(page, button(page.locator('.my-eldvatten-content'), 'Sign Out'));
    expect(sent).toEqual([{ endpoint: 'https://example.invalid/sign-out', active: false }]);
  });

  test('Sign out still works when push cleanup stalls', async ({ page }) => {
    await page.evaluate(() => {
      (window as any).PushManager ??= function () {};
      Object.defineProperty(navigator, 'serviceWorker', {
        configurable: true,
        value: { getRegistration: () => new Promise(() => {}) },
      });
    });
    await signOut(page, button(footer(page), 'Sign Out'));
  });
});
