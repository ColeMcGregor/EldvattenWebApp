import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { createInterface } from 'node:readline';
import {
  test as base,
  expect,
  type APIResponse,
  type BrowserContext,
  type Locator,
  type Page,
} from '@playwright/test';

export { expect };

// Authentication states written by e2e/auth.setup.ts.
export const ADMIN = 'playwright/.auth/suTest.json';
export const MEMBER = 'playwright/.auth/testuser01.json';
export const OTHER_MEMBER = 'playwright/.auth/testuser02.json';
export const ANONYMOUS = { cookies: [], origins: [] };

type Account = string | typeof ANONYMOUS;

// ---------------------------------------------------------------------------
// Django access for fixtures and cleanup
// ---------------------------------------------------------------------------

// One Django shell stays open per test worker, because starting Django is slow.
// It exits when the worker closes its input.
const SHELL_LOOP = `
import json, sys, traceback
from django.conf import settings
for line in sys.stdin.buffer:
    reply = {}
    try:
        if not settings.DEBUG:
            raise RuntimeError('Browser tests require a DEBUG=True development server')
        request = json.loads(line)
        scope = {'args': request['args'], 'result': None}
        exec(request['script'], scope)
        reply['result'] = scope['result']
    except Exception:
        reply['error'] = traceback.format_exc()
    print('E2E_RESULT:' + json.dumps(reply), flush=True)
`;

type Shell = { child: ChildProcessWithoutNullStreams; lines: AsyncIterator<string> };
let shell: Shell | undefined;
let queue: Promise<unknown> = Promise.resolve();

function startShell(): Shell {
  const encoded = Buffer.from(SHELL_LOOP).toString('base64');
  const child = spawn('docker', ['compose', 'exec', '-T', 'web', 'python', 'manage.py', 'shell', '-c',
    `import base64; exec(base64.b64decode('${encoded}'))`], { windowsHide: true });
  child.stderr.on('data', (chunk) => process.stderr.write(chunk));
  child.stdin.on('error', () => {});
  child.on('error', (error) => console.error(error.message));
  return { child, lines: createInterface({ input: child.stdout })[Symbol.asyncIterator]() };
}

function stopDjango(): void {
  shell?.child.stdin.end();
  shell = undefined;
}

async function callDjango<T>(script: string, args: unknown): Promise<T> {
  shell ??= startShell();
  shell.child.stdin.write(`${JSON.stringify({ script, args })}\n`);
  for (;;) {
    const { value, done } = await shell.lines.next();
    if (done) {
      stopDjango();
      throw new Error('Could not reach Django. Start the app with "docker compose up -d".');
    }
    if (!value.startsWith('E2E_RESULT:')) continue;
    const reply = JSON.parse(value.slice('E2E_RESULT:'.length));
    if (reply.error) throw new Error(reply.error);
    return reply.result as T;
  }
}

/**
 * Run Python inside the local Django container. The script receives `args`
 * and may assign `result`, which is returned as parsed JSON.
 * Every call refuses to run unless Django has DEBUG=True.
 */
export function django<T = null>(script: string, args: unknown = null): Promise<T> {
  const call = queue.then(() => callDjango<T>(script, args));
  queue = call.catch(() => {});
  return call;
}

export type Users = Record<'suTest' | 'testuser01' | 'testuser02', { id: string; name: string }>;

let cachedUsers: Users | undefined;

/** Look up the seeded test accounts. Also confirms the server is in development mode. */
export async function users(): Promise<Users> {
  cachedUsers ??= await django<Users>(`
from accounts.models import User
names = ['suTest', 'testuser01', 'testuser02']
result = {u.username: {'id': str(u.pk), 'name': u.community_name}
          for u in User.objects.filter(username__in=names)}
missing = set(names) - set(result)
if missing:
    raise RuntimeError(f'Missing seeded test accounts: {sorted(missing)}')
`);
  return cachedUsers;
}

/** A prefix unique to one test, used to find and later remove its records. */
export function uniquePrefix(label: string): string {
  return `E2E-${label}-${Date.now()}-${randomBytes(3).toString('hex')}`;
}

/**
 * Delete every record whose name starts with `prefix`, plus the notifications
 * those records produced. Audit history is kept.
 */
export async function removeRecords(prefix: string, conversationIds: string[] = []): Promise<void> {
  await django(`
from django.apps import apps
from django.db import transaction
from community.models import ForumCategory, ForumBoard, ForumThread, ForumPost, ForumPostReport
from messaging.models import Conversation, Message, MessageReport
from notifications.models import Notification

prefix = args['prefix']
assert prefix.startswith('E2E-')

def remove(queryset, source_type=None):
    if source_type:
        ids = [str(pk) for pk in queryset.values_list('pk', flat=True)]
        Notification.objects.filter(source_type=source_type, source_id__in=ids).delete()
    queryset.delete()

with transaction.atomic():
    categories = ForumCategory.objects.filter(name__startswith=prefix)
    boards = ForumBoard.objects.filter(category__in=categories)
    threads = ForumThread.objects.filter(board__in=boards)
    posts = ForumPost.objects.filter(thread__in=threads)
    remove(ForumPostReport.objects.filter(post__in=posts), 'ForumPostReport')
    remove(posts, 'ForumPost')
    remove(threads, 'ForumThread')
    boards.delete()
    categories.delete()

    conversations = Conversation.objects.filter(title__startswith=prefix) | Conversation.objects.filter(pk__in=args['conversations'])
    messages = Message.objects.filter(conversation__in=conversations)
    remove(MessageReport.objects.filter(message__in=messages), 'MessageReport')
    remove(MessageReport.objects.filter(reported_conversation_id__in=conversations.values_list('pk', flat=True)), 'MessageReport')
    remove(messages, 'Message')
    conversations.delete()

    for label, field in [
        ('actions.Action', 'title'),
        ('events.Event', 'title'),
        ('voting.Vote', 'title'),
        ('resources.Resource', 'title'),
        ('announcements.Announcement', 'title'),
        ('feedback.BugReport', 'description'),
        ('organization.CitizenshipClass', 'name'),
        ('auth.Group', 'name'),
        ('accounts.User', 'username'),
    ]:
        model = apps.get_model(label)
        remove(model.objects.filter(**{field + '__istartswith': prefix}), model.__name__)

    # Records the test deleted through the app leave their notifications behind.
    Notification.objects.filter(title__icontains=prefix).delete()
    Notification.objects.filter(message__icontains=prefix).delete()
`, { prefix, conversations: conversationIds });
}

// ---------------------------------------------------------------------------
// Browser helpers
// ---------------------------------------------------------------------------

/** `openAs` opens another signed-in (or anonymous) page that closes after the test. */
export const test = base.extend<{ openAs: (account: Account) => Promise<Page> }, { djangoShell: void }>({
  djangoShell: [async ({}, use) => {
    await use();
    stopDjango();
  }, { scope: 'worker', auto: true }],

  openAs: async ({ browser }, use) => {
    const contexts: BrowserContext[] = [];
    await use(async (account) => {
      const context = await browser.newContext({ storageState: account });
      contexts.push(context);
      return context.newPage();
    });
    await Promise.all(contexts.map((context) => context.close()));
  },
});

export function button(scope: Page | Locator, name: string | RegExp): Locator {
  return scope.getByRole('button', { name, exact: true });
}

export function link(scope: Page | Locator, name: string | RegExp): Locator {
  return scope.getByRole('link', { name, exact: true });
}

export function heading(page: Page, name: string | RegExp): Locator {
  return page.getByRole('heading', { level: 1, name, exact: true });
}

/**
 * Click a submit control and wait until Django has redirected and the next
 * page has loaded. A form that re-renders with errors fails here.
 */
export async function submit(control: Locator): Promise<void> {
  const page = control.page();
  await page.evaluate(() => { (window as any).__awaitingSubmit = true; });
  const [response] = await Promise.all([
    page.waitForResponse((r) => r.request().method() === 'POST' && r.request().isNavigationRequest()),
    control.click(),
  ]);
  if (response.status() !== 302) {
    await page.waitForLoadState();
    const errors = await page.locator('.errorlist, .errornote, [role="alert"]').allInnerTexts();
    throw new Error(`POST ${response.url()} returned ${response.status()}. ${errors.join(' ')}`);
  }
  await expect.poll(
    () => page.evaluate(() => !(window as any).__awaitingSubmit && document.readyState === 'complete')
      .catch(() => false),
    { message: 'The page after submitting did not load', timeout: 15_000 },
  ).toBe(true);
}

/** Read a numeric ID from a string, failing clearly when it is absent. */
export function idFrom(value: string | null, pattern: RegExp): string {
  const match = value?.match(pattern);
  if (!match) throw new Error(`Expected "${value}" to match ${pattern}`);
  return match[1];
}

/** Wait for the expected URL, then return the ID captured from it. */
export async function idFromUrl(page: Page, pattern: RegExp): Promise<string> {
  await expect(page).toHaveURL(pattern);
  return idFrom(page.url(), pattern);
}

async function csrfHeaders(page: Page) {
  const cookie = (await page.context().cookies()).find((c) => c.name === 'csrftoken');
  if (!cookie) throw new Error('No CSRF cookie; open a page with a form first');
  return { 'X-CSRFToken': cookie.value };
}

export async function postForm(page: Page, url: string, form: Record<string, string> = {}): Promise<APIResponse> {
  return page.request.post(url, { form, headers: await csrfHeaders(page), maxRedirects: 0 });
}

export async function postJson(page: Page, url: string, data: unknown) {
  const response = await page.request.post(url, { data, headers: await csrfHeaders(page), maxRedirects: 0 });
  const isJson = (response.headers()['content-type'] ?? '').includes('application/json');
  return { status: response.status(), body: isJson ? await response.json() : {} };
}

export async function statusOf(page: Page, url: string): Promise<number> {
  return (await page.request.get(url, { maxRedirects: 0 })).status();
}

export async function expectLoginRedirect(page: Page, url: string): Promise<void> {
  const response = await page.request.get(url, { maxRedirects: 0 });
  expect(response.status(), `GET ${url}`).toBe(302);
  expect(response.headers().location, `GET ${url}`).toContain('/accounts/login/');
}

// ---------------------------------------------------------------------------
// Audit log helpers
// ---------------------------------------------------------------------------

export const AUDIT_URL = '/administration/system/logs/';

export type AuditRecord = {
  id: number;
  fields: Record<string, string>;
  previous: string;
  next: string;
  text: string;
};

async function auditIds(page: Page, filters: Record<string, string> = {}): Promise<number[]> {
  const response = await page.request.get(`${AUDIT_URL}?${new URLSearchParams(filters)}`);
  expect(response.status(), 'Audit log list').toBe(200);
  const html = await response.text();
  return [...html.matchAll(/aria-label="View audit record (\d+)"/g)].map((m) => Number(m[1]));
}

/**
 * Finds audit records created since the last `mark()`. Records left by
 * earlier steps or earlier runs can never satisfy a lookup.
 */
export class AuditTrail {
  private since = 0;

  constructor(private readonly page: Page) {}

  /** Call before performing the operation under test. */
  async mark(): Promise<void> {
    this.since = (await auditIds(this.page))[0] ?? 0;
  }

  async find(
    action: string,
    targetType: string,
    match: { label?: string; id?: string; source?: 'WEB_APP' | 'ADMIN' } = {},
  ): Promise<AuditRecord> {
    const source = match.source ?? 'WEB_APP';
    const ids = (await auditIds(this.page, { action, target_type: targetType, source }))
      .filter((id) => id > this.since);

    for (const id of ids) {
      await this.page.goto(`${AUDIT_URL}${id}/`);
      const fields = await this.page.locator('.administration-audit-detail-grid > div').evaluateAll(
        (rows) => Object.fromEntries(rows.map((row) => [
          row.querySelector('dt')!.textContent!.trim(),
          row.querySelector('dd')!.textContent!.trim(),
        ])),
      );
      // The list filter matches substrings, so "Action" also returns "ActionTarget".
      if (fields['Target Type'] !== targetType) continue;
      if (match.label && !fields['Target Label'].includes(match.label)) continue;
      if (match.id && fields['Target ID'] !== match.id) continue;

      expect(fields['Action'].toUpperCase()).toBe(action);
      expect(fields['Source']).toBe(source === 'ADMIN' ? 'Django Admin' : 'Web App');
      const panels = this.page.locator('.administration-audit-value-panel');
      return {
        id,
        fields,
        previous: await panels.nth(0).innerText(),
        next: await panels.nth(1).innerText(),
        text: await this.page.locator('.administration-audit-page').innerText(),
      };
    }
    throw new Error(`No new ${action} audit record for ${targetType} ${JSON.stringify(match)}`);
  }
}
