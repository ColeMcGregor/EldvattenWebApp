import {
  test, expect, ADMIN, MEMBER,
  button, heading, removeRecords, statusOf, submit, uniquePrefix,
} from './helpers';

const CREATE_URL = '/resources/manage/create/';

let prefix: string;

async function openCreateForm(page: import('@playwright/test').Page) {
  await page.goto(CREATE_URL);
  await expect(heading(page, 'Create Resource')).toBeVisible();
  await page.locator('#id_resource_type').selectOption('FILE');
  await expect(page.locator('#id_file')).toBeVisible();
}

async function fillFileResource(
  page: import('@playwright/test').Page,
  title: string,
  file: { name: string; mimeType: string; buffer: Buffer },
) {
  await openCreateForm(page);
  await page.locator('#id_title').fill(title);
  await page.locator('#id_visibility').selectOption('MEMBERS');
  await page.locator('#id_file').setInputFiles(file);
}

test.describe('Resource uploads', () => {
  test.use({ storageState: ADMIN });

  test.beforeEach(() => {
    prefix = uniquePrefix('Resource');
  });

  test.afterEach(async () => {
    await removeRecords(prefix);
  });

  test('Create form shows the 100 MB limit and allowed types', async ({ page }) => {
    await openCreateForm(page);
    await expect(page.locator('body')).toContainText('100 MB or smaller');
    await expect(page.locator('body')).toContainText('HEIC');
    await expect(page.locator('body')).toContainText('HEIF');
    await expect(page.locator('#id_file')).toHaveAttribute(
      'accept',
      '.pdf,.txt,.md,.csv,.doc,.docx,.odt,.rtf,.png,.jpg,.jpeg,.heic,.heif',
    );
  });

  test('Manager can upload an allowed PDF and a member can download it', async ({ page, openAs }) => {
    const title = `${prefix} Handbook`;
    await fillFileResource(page, title, {
      name: 'handbook.pdf',
      mimeType: 'application/pdf',
      buffer: Buffer.from('%PDF-1.4 e2e handbook'),
    });
    await submit(button(page, 'Create Resource'));
    await expect(heading(page, title)).toBeVisible();

    const memberPage = await openAs(MEMBER);
    await memberPage.goto('/resources/');
    await expect(memberPage.getByRole('link', { name: title, exact: true })).toBeVisible();
    const download = memberPage.waitForEvent('download');
    await memberPage.getByRole('link', { name: title, exact: true }).click();
    expect((await download).suggestedFilename()).toBe('handbook.pdf');
  });

  test('Manager can upload HEIC and HEIF images', async ({ page }) => {
    for (const filename of ['photo.heic', 'photo.heif']) {
      const title = `${prefix} ${filename}`;
      await fillFileResource(page, title, {
        name: filename,
        mimeType: 'image/heic',
        buffer: Buffer.from('heic-bytes'),
      });
      await submit(button(page, 'Create Resource'));
      await expect(heading(page, title)).toBeVisible();
    }
  });

  test('Disallowed and empty files are rejected', async ({ page }) => {
    await fillFileResource(page, `${prefix} Blocked`, {
      name: 'payload.exe',
      mimeType: 'application/octet-stream',
      buffer: Buffer.from('not-allowed'),
    });
    await button(page, 'Create Resource').click();
    await expect(page.locator('body')).toContainText('PDF, text');
    await expect(page).toHaveURL(CREATE_URL);

    await fillFileResource(page, `${prefix} Empty`, {
      name: 'empty.txt',
      mimeType: 'text/plain',
      buffer: Buffer.alloc(0),
    });
    await button(page, 'Create Resource').click();
    await expect(page.locator('body')).toContainText('empty');
    await expect(page).toHaveURL(CREATE_URL);
  });

  test('Editing a file resource without a new upload keeps the current file', async ({ page }) => {
    const title = `${prefix} Keep File`;
    await fillFileResource(page, title, {
      name: 'keep.txt',
      mimeType: 'text/plain',
      buffer: Buffer.from('keep-me'),
    });
    await submit(button(page, 'Create Resource'));
    await page.getByRole('link', { name: 'Edit Resource', exact: true }).click();
    await expect(heading(page, 'Edit Resource')).toBeVisible();
    await expect(page.locator('body')).toContainText('Current file: keep.txt');
    await page.locator('#id_description').fill('Updated without replacing the file');
    await submit(button(page, 'Save Changes'));
    await expect(heading(page, title)).toBeVisible();
    await expect(page.locator('body')).toContainText('keep.txt');
  });
});

test.describe('Resource upload access', () => {
  test.use({ storageState: MEMBER });

  test('Member cannot open the resource create form', async ({ page }) => {
    expect(await statusOf(page, CREATE_URL)).toBe(403);
  });
});
