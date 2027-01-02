import {
  test, expect, MEMBER, heading,
} from './helpers';

test.use({
  storageState: MEMBER,
  userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1',
  viewport: { width: 390, height: 844 },
});

test.describe('Mobile member app', () => {
  test('Bottom navigation opens the main member pages', async ({ page }) => {
    await page.goto('/tavern/main/');
    await expect(page.locator('.app-mobile-body')).toBeVisible();
    await expect(page.locator('.mobile-bottom-navigation')).toBeVisible();
    await expect(page.locator('.app-desktop-shell')).toHaveCount(0);

    await page.locator('.mobile-bottom-link', { hasText: 'Events' }).click();
    await expect(page).toHaveURL(/\/events\/$/);
    await expect(heading(page, 'Events')).toBeVisible();

    await page.locator('.mobile-bottom-link', { hasText: 'Messages' }).click();
    await expect(page).toHaveURL(/\/messages\/$/);
    await expect(heading(page, 'Messages')).toBeVisible();

    await page.locator('.mobile-bottom-link', { hasText: 'My EldVatten' }).click();
    await expect(page).toHaveURL(/\/accounts\/my-eldvatten\/$/);
    await expect(page.locator('.mobile-my-eldvatten-tabs')).toBeVisible();
  });

  test('More menu opens the remaining member pages', async ({ page }) => {
    await page.goto('/tavern/main/');
    await page.locator('[data-mobile-more-toggle]').click();
    await expect(page.locator('[data-mobile-more-menu]')).toBeVisible();

    await page.locator('.mobile-more-link', { hasText: 'Voting' }).click();
    await expect(page).toHaveURL(/\/votes\/$/);
    await expect(heading(page, 'My Votes')).toBeVisible();

    await page.locator('[data-mobile-more-toggle]').click();
    await page.locator('.mobile-more-link', { hasText: 'Resources' }).click();
    await expect(page).toHaveURL(/\/resources\/$/);
    await expect(heading(page, 'Resources')).toBeVisible();

    await page.locator('[data-mobile-more-toggle]').click();
    await page.locator('.mobile-more-link', { hasText: 'Directory' }).click();
    await expect(page).toHaveURL(/\/directory\/$/);
    await expect(heading(page, 'Directory')).toBeVisible();
  });
});
