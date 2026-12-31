import type { Page } from '@playwright/test';
import {
  test, expect, ADMIN, MEMBER, OTHER_MEMBER, ANONYMOUS,
  AuditTrail, button, django, expectLoginRedirect, heading, link,
  removeRecords, statusOf, submit, uniquePrefix, users,
} from './helpers';

const REPORT_URL = '/feedback/report/';
const RECEIVED_URL = '/feedback/received/';
const MY_REPORTS_URL = '/feedback/reports/';
const MANAGEMENT_URL = '/administration/system/bug-reports/';
const FEED_URL = '/accounts/my-eldvatten/?section=notifications';

const report = {
  contact_email: 'feedback-test@example.com',
  expected_behavior: 'The requested content should appear.',
  steps_to_reproduce: 'Open the page and select the item.',
  page_url: 'http://localhost:8000/community/',
};

let prefix: string;
let description: string;

async function fillReport(page: Page, text: string) {
  await page.goto(REPORT_URL);
  for (const [field, value] of Object.entries({ description: text, ...report })) {
    await page.locator(`#id_${field}`).fill(value);
  }
}

async function submitReport(page: Page, text = description): Promise<string> {
  await fillReport(page, text);
  await submit(button(page, 'Submit Bug Report'));
  await expect(page).toHaveURL(RECEIVED_URL);
  await expect(heading(page, 'Bug Report Received')).toBeVisible();
  return django<string>(
    'from feedback.models import BugReport\nresult = str(BugReport.objects.get(description=args).pk)',
    text,
  );
}

async function expectRateLimited(page: Page) {
  await fillReport(page, `${prefix} immediate repeat should be rejected.`);
  const [response] = await Promise.all([
    page.waitForResponse((r) => r.request().method() === 'POST'),
    button(page, 'Submit Bug Report').click(),
  ]);
  expect(response.status()).toBe(429);
  expect(Number(response.headers()['retry-after'])).toBeGreaterThan(0);
  await expect(page.locator('body')).toContainText('submission limit');
}

async function saveChanges(admin: Page) {
  await submit(button(admin, 'Save Changes'));
  await expect(admin.getByRole('status')).toContainText('Bug report updated.');
}

function notification(page: Page, title: string) {
  return page.locator('.notification-item').filter({
    has: page.locator('.notification-item-title', { hasText: new RegExp(`^\\s*${title}\\s*$`) }),
  });
}

function expectPrivate(auditText: string) {
  expect(auditText).not.toContain(report.contact_email);
  expect(auditText).not.toContain(prefix);
}

test.describe('Bug report form', () => {
  test.use({ storageState: ANONYMOUS });

  test('Anonymous visitor can open the report form', async ({ page }) => {
    await page.goto(REPORT_URL);
    await expect(heading(page, 'Report a Bug')).toBeVisible();
    for (const field of ['description', ...Object.keys(report)]) {
      await expect(page.locator(`#id_${field}`)).toBeVisible();
    }
    await expect(button(page, 'Submit Bug Report')).toBeVisible();
    await expect(link(page, 'View My Bug Reports')).toHaveCount(0);
  });

  test('A description that is too short is rejected', async ({ page }) => {
    await page.goto(REPORT_URL);
    await page.locator('#id_description').fill('Short');
    await button(page, 'Submit Bug Report').click();
    await expect(page.getByRole('alert')).toContainText('at least 10 characters');
    await expect(page).toHaveURL(REPORT_URL);
  });

  test('Page URL is filled in from the reporting link', async ({ page }) => {
    const origin = 'http://localhost:8000/events/';
    await page.goto(`${REPORT_URL}?page=${encodeURIComponent(origin)}`);
    await expect(page.locator('#id_page_url')).toHaveValue(origin);
  });

  test('Anonymous visitors must sign in to see reports', async ({ page }) => {
    for (const url of [MY_REPORTS_URL, `${MY_REPORTS_URL}1/`, MANAGEMENT_URL, `${MANAGEMENT_URL}1/`]) {
      await expectLoginRedirect(page, url);
    }
  });
});

test.describe('Bug report submissions', () => {
  test.use({ storageState: MEMBER });
  test.describe.configure({ timeout: 90_000 });

  test.beforeEach(async () => {
    prefix = uniquePrefix('Feedback');
    description = `${prefix} the content fails to render.`;
    // The app allows one report per minute, so clear earlier quotas in the
    // development database. The limit still applies within each test.
    await django('from feedback.models import SubmissionThrottle\nSubmissionThrottle.objects.all().delete()');
  });

  test.afterEach(() => removeRecords(prefix));

  test('Anonymous report is accepted once, audited privately, and shown to admins', async ({ openAs }) => {
    const visitor = await openAs(ANONYMOUS);
    const admin = await openAs(ADMIN);
    const audit = new AuditTrail(admin);
    await audit.mark();

    const id = await submitReport(visitor);
    await expect(link(visitor, 'Return to Home')).toBeVisible();
    await expectRateLimited(visitor);

    const record = await audit.find('CREATE', 'BugReport', { id });
    expect(record.fields['Actor']).toBe('System');
    expect(record.fields['Target Label']).toBe(`Bug Report #${id}`);
    expect(record.next).toContain("'NEW'");
    expectPrivate(record.text);

    await admin.goto(`${MANAGEMENT_URL}${id}/`);
    await expect(admin.locator('.administration-audit-page')).toContainText('Anonymous visitor');
    await expect(admin.locator('.administration-audit-page')).toContainText(description);
  });

  test('Member report is audited under their name and notifies an admin', async ({ page, openAs }) => {
    const admin = await openAs(ADMIN);
    const audit = new AuditTrail(admin);
    await audit.mark();

    const id = await submitReport(page);
    await link(page, 'View My Bug Reports').click();
    await expect(heading(page, 'My Bug Reports')).toBeVisible();
    const card = page.locator('.feedback-report-card', { hasText: description });
    await expect(card.locator('.feedback-report-status')).toHaveText('New');
    await link(card, `Bug Report #${id}`).click();
    await expect(heading(page, `Bug Report #${id}`)).toBeVisible();
    for (const value of [description, report.expected_behavior, report.steps_to_reproduce, report.page_url]) {
      await expect(page.locator('.feedback-report-view-card')).toContainText(value);
    }
    await expectRateLimited(page);

    const record = await audit.find('CREATE', 'BugReport', { id });
    expect(record.fields['Actor']).toBe((await users()).testuser01.name);
    expect(record.next).toContain("'NEW'");
    expectPrivate(record.text);

    await admin.goto(FEED_URL);
    const item = notification(admin, `New Bug Report #${id}`);
    await expect(item.locator('.notification-item-meta')).toContainText('System');
    await expect(item.locator('.notification-unread-indicator')).toHaveText('Unread');
    await item.locator('a.notification-item-open').click();
    await expect(admin).toHaveURL(`${MANAGEMENT_URL}${id}/`);
    await expect(heading(admin, `Bug Report #${id}`)).toBeVisible();
    await expect(admin.locator('.administration-audit-page')).toContainText(description);
    await expect(admin.locator('.administration-audit-page')).toContainText('@testuser01');

    await admin.goto(FEED_URL);
    await expect(item).toBeVisible();
    await expect(item.locator('.notification-unread-indicator')).toHaveCount(0);
  });

  test('Admin triages a report and the member follows its status', async ({ page, openAs }) => {
    const id = await submitReport(page);
    const admin = await openAs(ADMIN);
    const audit = new AuditTrail(admin);
    const notes = `${prefix} private investigation notes`;
    const row = admin.locator('.administration-audit-table tbody tr', { hasText: description });

    await test.step('Open the report from Audit & System', async () => {
      await admin.goto('/administration/system/');
      await link(admin, /Bug Reports/).click();
      await expect(heading(admin, 'Bug Reports')).toBeVisible();
      await link(row, `View bug report ${id}`).click();
      await expect(heading(admin, `Bug Report #${id}`)).toBeVisible();
      await expect(admin.locator('#id_status')).toHaveValue('NEW');
    });

    await test.step('Change the status', async () => {
      await audit.mark();
      await admin.locator('#id_status').selectOption('INVESTIGATING');
      await saveChanges(admin);
      await expect(admin.locator('#id_status')).toHaveValue('INVESTIGATING');
      const record = await audit.find('UPDATE', 'BugReport', { id });
      expect(record.previous).toContain("'NEW'");
      expect(record.next).toContain("'INVESTIGATING'");
      expectPrivate(record.text);
    });

    await test.step('Add internal notes', async () => {
      await admin.goto(`${MANAGEMENT_URL}${id}/`);
      await audit.mark();
      await admin.locator('#id_admin_notes').fill(notes);
      await saveChanges(admin);
      await expect(admin.locator('#id_admin_notes')).toHaveValue(notes);
      const record = await audit.find('UPDATE', 'BugReport', { id });
      expect(record.text).toContain('Internal notes updated.');
      expectPrivate(record.text);
    });

    await test.step('Filter the list by status', async () => {
      await admin.goto(MANAGEMENT_URL);
      await admin.locator('#bug-report-status').selectOption('INVESTIGATING');
      await button(admin, 'Apply Filters').click();
      await expect(admin).toHaveURL(/status=INVESTIGATING/);
      await expect(row).toContainText('Investigating');
      await admin.locator('#bug-report-status').selectOption('NEW');
      await button(admin, 'Apply Filters').click();
      await expect(admin).toHaveURL(/status=NEW/);
      await expect(row).toHaveCount(0);
    });

    await test.step('Member sees the update without internal notes', async () => {
      await page.goto(FEED_URL);
      const item = notification(page, `Bug Report #${id} Updated`);
      await expect(item).toContainText('Status changed to Investigating.');
      await item.locator('a.notification-item-open').click();
      await expect(page).toHaveURL(`${MY_REPORTS_URL}${id}/`);
      await expect(page.locator('.feedback-report-status')).toHaveText('Investigating');
      await expect(page.locator('body')).not.toContainText(notes);
    });
  });

  test('Members cannot open management pages or another member\'s report', async ({ page, openAs }) => {
    const id = await submitReport(page);
    expect(await statusOf(page, MANAGEMENT_URL)).toBe(403);
    expect(await statusOf(page, `${MANAGEMENT_URL}${id}/`)).toBe(403);

    const other = await openAs(OTHER_MEMBER);
    expect(await statusOf(other, `${MY_REPORTS_URL}${id}/`)).toBe(404);
    await other.goto(MY_REPORTS_URL);
    await expect(heading(other, 'My Bug Reports')).toBeVisible();
    await expect(other.locator('body')).not.toContainText(prefix);
  });
});
