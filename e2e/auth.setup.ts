import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { test as setup, expect, users } from './helpers';

const authDirectory = join(process.cwd(), 'playwright', '.auth');

const accounts = [
  { username: 'suTest', passwordVariable: 'E2E_SUTEST_PASSWORD' },
  { username: 'testuser01', passwordVariable: 'E2E_TESTUSER01_PASSWORD' },
  { username: 'testuser02', passwordVariable: 'E2E_TESTUSER02_PASSWORD' },
];

// The suites create and remove records, so stop here unless this is a
// local development server with the seeded test accounts.
setup.beforeAll(async () => {
  await users();
});

for (const { username, passwordVariable } of accounts) {
  setup(`Authenticate ${username}`, async ({ page }) => {
    const password = process.env[passwordVariable];
    if (!password) {
      throw new Error(`Set ${passwordVariable} in .env.playwright`);
    }

    const loginPage = await page.goto('/accounts/login/');
    expect(loginPage?.status(), 'Login page').toBe(200);
    await page.getByLabel('Username').fill(username);
    await page.getByLabel('Password').fill(password);

    const [response] = await Promise.all([
      page.waitForResponse((r) => r.request().method() === 'POST'),
      page.getByRole('button', { name: 'Login', exact: true }).click(),
    ]);
    expect(response.status(), `Login for ${username} was rejected`).toBe(302);

    // Login passes through a short sync page before landing in The Tavern.
    await expect(page).toHaveURL(/\/tavern\/main\/$/, { timeout: 15_000 });
    await expect(
      page.getByRole('navigation', { name: 'EldVatten application navigation' }),
    ).toBeVisible();

    mkdirSync(authDirectory, { recursive: true });
    await page.context().storageState({ path: join(authDirectory, `${username}.json`) });
  });
}
