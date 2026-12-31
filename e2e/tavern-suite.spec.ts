import type { Locator, Page } from '@playwright/test';
import {
  test, expect, ADMIN, MEMBER, OTHER_MEMBER, ANONYMOUS,
  button, django, expectLoginRedirect, heading, idFrom, idFromUrl, link,
  postForm, removeRecords, statusOf, submit, uniquePrefix, users,
} from './helpers';

const TAVERN_URL = '/community/';
const DRAFTS_URL = '/community/drafts/';
const OPENING = 'Opening post for the Tavern tests.';
const REPLY = 'Existing reply for the Tavern tests.';

type Named = { id: string; name: string; url: string };
type Tavern = {
  category: Named;
  board: Named;
  otherBoard: Named;
  thread: Named;
  otherThread: Named;
  postId: string;
  replyId: string;
};

let prefix: string;
let tavern: Tavern;

const boardUrl = (id: string) => `/community/boards/${id}/`;
const threadUrl = (id: string) => `/community/threads/${id}/`;
const breadcrumbs = (page: Page) => page.getByRole('navigation', { name: 'Breadcrumb' });
const statusLabel = (scope: Page | Locator, label: string) =>
  scope.locator('.forum-status-label', { hasText: label });
const post = (page: Page, id: string) => page.locator(`#post-${id}`);
const draft = (page: Page, text: string) => page.locator('.my-post-item', { hasText: text });

/** Each test gets its own category with two boards and two threads written by the admin. */
async function createTavern(): Promise<Tavern> {
  const ids = await django<Record<string, string>>(`
from accounts.models import User
from community.models import ForumCategory, ForumBoard
from community.services import create_forum_thread, create_forum_post

admin = User.objects.get(username='suTest')
category = ForumCategory.objects.create(name=args['prefix'] + ' Category', display_order=9000)
board = ForumBoard.objects.create(category=category, name=args['prefix'] + ' Board')
other_board = ForumBoard.objects.create(category=category, name=args['prefix'] + ' Second Board')
thread = create_forum_thread(user=admin, board=board, title=args['prefix'] + ' Thread', body=args['opening'])
opening = thread.posts.get()
reply = create_forum_post(user=admin, thread=thread, body=args['reply'])
other = create_forum_thread(user=admin, board=board, title=args['prefix'] + ' Second Thread', body='Second opening post.')
result = {key: str(value.pk) for key, value in dict(
    category=category, board=board, otherBoard=other_board, thread=thread,
    otherThread=other, post=opening, reply=reply).items()}
`, { prefix, opening: OPENING, reply: REPLY });

  const named = (id: string, name: string, url: string) => ({ id, name: `${prefix} ${name}`, url });
  return {
    category: named(ids.category, 'Category', `${TAVERN_URL}#category-${ids.category}`),
    board: named(ids.board, 'Board', boardUrl(ids.board)),
    otherBoard: named(ids.otherBoard, 'Second Board', boardUrl(ids.otherBoard)),
    thread: named(ids.thread, 'Thread', threadUrl(ids.thread)),
    otherThread: named(ids.otherThread, 'Second Thread', threadUrl(ids.otherThread)),
    postId: ids.post,
    replyId: ids.reply,
  };
}

async function openMenu(menu: Locator): Promise<Locator> {
  await menu.locator('summary').click();
  await expect(menu).toHaveAttribute('open');
  return menu;
}

const moderation = (page: Page) => openMenu(page.locator('.forum-moderation-actions'));
const postMenu = (target: Locator) => openMenu(target.locator('.forum-post-menu'));

async function attachLink(page: Page, label: string, url: string) {
  await page.locator('#id_attachments-0-label').fill(label);
  await page.locator('#id_attachments-0-url').fill(url);
  await page.locator('#id_attachments-0-display_order').fill('0');
}

async function startThread(page: Page, title: string, body: string) {
  await page.goto(tavern.board.url);
  await link(page, 'Create Thread').click();
  await page.locator('#id_title').fill(title);
  await page.locator('#id_body').fill(body);
}

async function reply(page: Page, body: string): Promise<string> {
  await page.locator('#reply #id_body').fill(body);
  await submit(button(page, 'Post Reply'));
  const created = page.locator('.forum-post', { hasText: body });
  return idFrom(await created.getAttribute('id'), /^post-(\d+)$/);
}

async function editBoard(page: Page, change: () => Promise<unknown>) {
  await page.goto(tavern.board.url);
  await link(page, 'Edit Board').click();
  await change();
  await submit(button(page, 'Save Changes'));
  await expect(page).toHaveURL(tavern.board.url);
}

test.describe('Tavern access for visitors', () => {
  test.use({ storageState: ANONYMOUS });

  test('Anonymous visitors must sign in', async ({ page }) => {
    for (const url of [TAVERN_URL, DRAFTS_URL, '/community/search/', '/community/categories/create/']) {
      await expectLoginRedirect(page, url);
    }
  });
});

test.describe('Tavern', () => {
  test.describe.configure({ timeout: 60_000 });

  test.beforeEach(async () => {
    prefix = uniquePrefix('Tavern');
    tavern = await createTavern();
  });

  test.afterEach(() => removeRecords(prefix));

  test.describe('Member', () => {
    test.use({ storageState: MEMBER });

    test('Navigate from The Tavern to a post and back with breadcrumbs', async ({ page }) => {
      await page.goto(TAVERN_URL);
      await expect(heading(page, 'The Tavern')).toBeVisible();
      await expect(page.getByRole('navigation', { name: 'EldVatten application navigation' })).toBeVisible();

      await link(page, tavern.board.name).click();
      await expect(heading(page, tavern.board.name)).toBeVisible();
      await link(page.locator('#threads'), tavern.thread.name).click();
      await expect(heading(page, tavern.thread.name)).toBeVisible();

      await post(page, tavern.replyId).locator('.forum-post-number').click();
      await expect(page).toHaveURL(`${tavern.thread.url}#post-${tavern.replyId}`);
      await expect(post(page, tavern.replyId)).toContainText(REPLY);

      await link(breadcrumbs(page), tavern.board.name).click();
      await expect(page).toHaveURL(`${tavern.board.url}#threads`);
      await link(breadcrumbs(page), 'The Tavern').click();
      await expect(page).toHaveURL(TAVERN_URL);
    });

    test('Search finds a matching thread', async ({ page }) => {
      await page.goto(TAVERN_URL);
      await page.getByRole('searchbox', { name: 'Search The Tavern' }).fill(tavern.otherThread.name);
      const [response] = await Promise.all([
        page.waitForResponse((r) => new URL(r.url()).pathname === '/community/search/'),
        button(page, 'Search').click(),
      ]);
      expect(response.status(), 'Tavern search page').toBe(200);
      await expect(page.locator(`a[href*="${tavern.otherThread.url}"]`).first()).toBeVisible();
    });

    test('Follow a thread and subscribe to a board', async ({ page }) => {
      await page.goto(tavern.thread.url);
      await submit(button(page, 'Follow'));
      await expect(button(page, 'Unfollow')).toBeVisible();
      await submit(button(page, 'Unfollow'));
      await expect(button(page, 'Follow')).toBeVisible();

      await page.goto(tavern.board.url);
      await submit(button(page, 'Subscribe'));
      await expect(button(page, 'Unsubscribe')).toBeVisible();
      await submit(button(page, 'Unsubscribe'));
      await expect(button(page, 'Subscribe')).toBeVisible();
    });

    test('Reply with a quote, then edit and archive the reply', async ({ page }) => {
      await page.goto(tavern.thread.url);
      const opening = await postMenu(post(page, tavern.postId));
      await expect(link(opening, 'Edit')).toHaveCount(0);
      await link(opening, 'Quote').click();
      await expect(page.locator('.forum-quote-notice')).toContainText((await users()).suTest.name);
      await expect(page.locator('input[name="quoted_post_id"]')).toHaveValue(tavern.postId);

      const replyId = await reply(page, 'A quoted reply.');
      const mine = post(page, replyId);
      expect(await django<boolean>(`
from community.models import ForumPostQuote
result = ForumPostQuote.objects.filter(post_id=args[0], quoted_post_id=args[1]).exists()
`, [replyId, tavern.postId])).toBe(true);

      await link(await postMenu(mine), 'Edit').click();
      await page.locator('#id_body').fill('An edited reply.');
      await submit(button(page, 'Save Changes'));
      await expect(mine.locator('.forum-post-body')).toHaveText('An edited reply.');
      await expect(mine.locator('.forum-post-meta')).toContainText('Edited');

      await submit(button(await postMenu(mine), 'Archive'));
      await expect(mine).toHaveClass(/forum-post-archived/);
      await expect(mine).toContainText('This post has been archived.');
      await expect(mine).not.toContainText('An edited reply.');
    });

    test('Save, edit, and delete a thread draft', async ({ page }) => {
      const title = `${prefix} Draft`;
      await startThread(page, title, 'Unfinished draft body.');
      await submit(button(page, 'Save Draft'));
      await expect(page).toHaveURL(DRAFTS_URL);

      await link(draft(page, title), 'Continue Writing').click();
      await expect(page.locator('#id_title')).toHaveValue(title);
      await expect(page.locator('#id_body')).toHaveValue('Unfinished draft body.');
      await page.locator('#id_title').fill(`${title} Revised`);
      await submit(button(page, 'Save Draft'));
      await expect(draft(page, title)).toHaveCount(1);

      page.once('dialog', (dialog) => dialog.accept());
      await submit(button(draft(page, `${title} Revised`), 'Delete Draft'));
      await expect(draft(page, title)).toHaveCount(0);

      await link(page, 'Return to The Tavern').click();
      await expect(page).toHaveURL(TAVERN_URL);
    });

    test('Publish a thread draft with its link', async ({ page }) => {
      const title = `${prefix} Published`;
      await startThread(page, title, 'Saved opening post.');
      await attachLink(page, 'Thread Link', 'https://example.com/thread-link');
      await submit(button(page, 'Save Draft'));

      await link(draft(page, title), 'Continue Writing').click();
      await expect(page.locator('#id_attachments-0-url')).toHaveValue('https://example.com/thread-link');
      await submit(button(page, 'Create Thread'));
      await expect(heading(page, title)).toBeVisible();
      await expect(link(page, 'Thread Link')).toHaveAttribute('href', 'https://example.com/thread-link');

      await link(page, 'My Drafts').click();
      await expect(heading(page, 'My Drafts')).toBeVisible();
      await expect(draft(page, title)).toHaveCount(0);
    });

    test('Publish a reply draft with its link', async ({ page }) => {
      const body = `${prefix} reply draft`;
      await page.goto(tavern.thread.url);
      await page.locator('#reply #id_body').fill(body);
      await attachLink(page, 'Reply Link', 'https://example.com/reply-link');
      await submit(button(page, 'Save Draft'));

      await link(draft(page, body), 'Continue Writing').click();
      await expect(page.locator('#reply #id_body')).toHaveValue(body);
      await expect(page.locator('#id_attachments-0-url')).toHaveValue('https://example.com/reply-link');
      await submit(button(page, 'Post Reply'));
      await expect(page.locator('.forum-post', { hasText: body })).toContainText('Reply Link');

      await page.goto(DRAFTS_URL);
      await expect(heading(page, 'My Drafts')).toBeVisible();
      await expect(draft(page, body)).toHaveCount(0);
    });

    test('Another member cannot open or delete a private draft', async ({ page, openAs }) => {
      const title = `${prefix} Private Draft`;
      await startThread(page, title, 'Owner-only text.');
      await submit(button(page, 'Save Draft'));
      const resume = (await link(draft(page, title), 'Continue Writing').getAttribute('href'))!;
      const draftId = idFrom(resume, /draft=(\d+)/);

      const other = await openAs(OTHER_MEMBER);
      await other.goto(DRAFTS_URL);
      await expect(heading(other, 'My Drafts')).toBeVisible();
      await expect(draft(other, title)).toHaveCount(0);
      expect(await statusOf(other, resume)).toBe(404);
      expect((await postForm(other, `${DRAFTS_URL}${draftId}/delete/`)).status()).toBe(404);

      await page.reload();
      await expect(draft(page, title)).toBeVisible();
    });

    test('A thread without a title is rejected', async ({ page }) => {
      // Whitespace passes the browser check, so Django has to reject it.
      await startThread(page, '   ', 'Body without a title.');
      await button(page, 'Create Thread').click();
      await expect(page.locator('.errorlist')).toContainText('This field is required.');
      await page.goto(tavern.board.url);
      await expect(page.locator('.forum-thread-row')).toHaveCount(2);
    });

    test('Management and moderation controls are unavailable', async ({ page }) => {
      await page.goto(TAVERN_URL);
      await expect(link(page, tavern.board.name)).toBeVisible();
      await expect(link(page, 'Create Category')).toHaveCount(0);
      await expect(page.locator('.forum-category-actions')).toHaveCount(0);

      await page.goto(tavern.thread.url);
      await expect(heading(page, tavern.thread.name)).toBeVisible();
      await expect(page.locator('.forum-moderation-actions')).toHaveCount(0);

      for (const url of [
        '/community/categories/create/',
        `${tavern.board.url}edit/`,
        ...['move', 'merge', 'split', 'move-posts'].map((action) => `${tavern.thread.url}${action}/`),
      ]) {
        expect(await statusOf(page, url), url).toBe(403);
      }
      expect((await postForm(page, `${tavern.thread.url}lock/`)).status()).toBe(403);
    });
  });

  test.describe('Administrator', () => {
    test.use({ storageState: ADMIN });

    test('Create, edit, archive, and restore a category and board', async ({ page }) => {
      const categoryName = `${prefix} New Category`;
      const boardName = `${prefix} New Board`;
      const category = page.locator('.forum-category', { hasText: categoryName });

      await page.goto(TAVERN_URL);
      await link(page, 'Create Category').click();
      await page.locator('#id_name').fill(categoryName);
      await page.locator('#id_display_order').fill('9000');
      await submit(button(page, 'Create Category'));

      await link(category, 'Edit').click();
      await page.locator('#id_name').fill(`${categoryName} Edited`);
      await submit(button(page, 'Save Changes'));
      await expect(category.getByRole('heading', { name: `${categoryName} Edited` })).toBeVisible();

      await link(category, 'Create Board').click();
      await page.locator('#id_name').fill(boardName);
      await submit(button(page, 'Create Board'));
      const url = boardUrl(await idFromUrl(page, /\/community\/boards\/(\d+)\/$/));

      await link(page, 'Edit Board').click();
      await page.locator('#id_name').fill(`${boardName} Edited`);
      await submit(button(page, 'Save Changes'));
      await expect(heading(page, `${boardName} Edited`)).toBeVisible();

      await submit(button(page, 'Archive Board'));
      await expect(page.locator('.forum-board-row', { hasText: boardName })).toHaveCount(0);
      await page.goto(url);
      await expect(statusLabel(page, 'Archived')).toBeVisible();
      await submit(button(page, 'Restore Board'));
      await expect(button(page, 'Archive Board')).toBeVisible();
      await expect(statusLabel(page, 'Archived')).toHaveCount(0);

      await page.goto(TAVERN_URL);
      await submit(button(category, 'Archive'));
      await expect(category).toHaveCount(0);
      await link(page, 'Show Archived').click();
      await expect(statusLabel(category, 'Archived')).toBeVisible();
      await submit(button(category, 'Restore'));
      await expect(button(category, 'Archive')).toBeVisible();
      await expect(statusLabel(category, 'Archived')).toHaveCount(0);
    });

    test('Create, rename, pin, archive, and restore a thread', async ({ page }) => {
      const title = `${prefix} Managed`;
      await startThread(page, title, OPENING);
      await submit(button(page, 'Create Thread'));
      const id = await idFromUrl(page, /\/community\/threads\/(\d+)\/$/);

      await link(page, 'Edit Thread').click();
      await page.locator('#id_title').fill(`${title} Edited`);
      await submit(button(page, 'Save Changes'));
      await expect(heading(page, `${title} Edited`)).toBeVisible();

      await submit(button(await moderation(page), 'Pin'));
      await expect(statusLabel(page, 'Pinned')).toBeVisible();
      await submit(button(await moderation(page), 'Unpin'));
      await expect(statusLabel(page, 'Pinned')).toHaveCount(0);

      await submit(button(page, 'Archive Thread'));
      await expect(page).toHaveURL(tavern.board.url);
      await expect(page.locator(`#thread-${id}`)).toHaveCount(0);
      await link(page, 'Show Archived').click();
      await link(page.locator(`#thread-${id}`), `${title} Edited`).click();
      await expect(statusLabel(page, 'Archived')).toBeVisible();
      await submit(button(page, 'Restore Thread'));
      await expect(button(page, 'Archive Thread')).toBeVisible();
      await expect(statusLabel(page, 'Archived')).toHaveCount(0);
    });

    test('Archive and restore a post', async ({ page }) => {
      const target = post(page, tavern.replyId);
      await page.goto(tavern.thread.url);
      await submit(button(await postMenu(target), 'Archive'));
      await expect(target).toHaveClass(/forum-post-archived/);
      await submit(button(await postMenu(target), 'Restore'));
      await expect(target).not.toHaveClass(/forum-post-archived/);
      await expect(target.locator('.forum-post-body')).toHaveText(REPLY);
    });

    test('Locking a thread or board stops members from posting', async ({ page, openAs }) => {
      const member = await openAs(MEMBER);
      await page.goto(tavern.thread.url);
      await submit(button(await moderation(page), 'Lock'));
      await expect(statusLabel(page, 'Locked')).toBeVisible();

      await member.goto(tavern.thread.url);
      await expect(statusLabel(member, 'Locked')).toBeVisible();
      await expect(member.locator('#reply')).toHaveCount(0);
      expect((await postForm(member, `${tavern.thread.url}post/`, { body: 'Blocked reply' })).status()).toBe(403);

      await submit(button(await moderation(page), 'Unlock'));
      await member.reload();
      await expect(member.locator('#reply')).toBeVisible();

      await page.goto(tavern.board.url);
      await submit(button(page, 'Lock Board'));
      await member.goto(tavern.board.url);
      await expect(statusLabel(member, 'Locked')).toBeVisible();
      await expect(link(member, 'Create Thread')).toHaveCount(0);
      await submit(button(page, 'Unlock Board'));
      await member.reload();
      await expect(link(member, 'Create Thread')).toBeVisible();
    });

    test('Move a thread to another board', async ({ page }) => {
      const { thread, board, otherBoard } = tavern;
      await page.goto(thread.url);
      await link(await moderation(page), 'Move Thread').click();
      await page.locator('#id_destination_board').selectOption(otherBoard.id);
      await submit(button(page, 'Move Thread'));
      await expect(page).toHaveURL(thread.url);
      await expect(link(breadcrumbs(page), otherBoard.name)).toBeVisible();

      await page.goto(board.url);
      await expect(heading(page, board.name)).toBeVisible();
      await expect(page.locator(`#thread-${thread.id}`)).toHaveCount(0);
      await page.goto(otherBoard.url);
      await expect(page.locator(`#thread-${thread.id}`)).toBeVisible();
    });

    test('Move a post into another thread', async ({ page }) => {
      const { thread, otherThread, replyId } = tavern;
      await page.goto(thread.url);
      await link(await moderation(page), 'Move Posts').click();
      await page.locator('#id_destination_thread').selectOption(otherThread.id);
      await page.locator('#id_posts').selectOption(replyId);
      await submit(button(page, 'Move Posts'));
      await expect(page).toHaveURL(otherThread.url);
      await expect(post(page, replyId)).toBeVisible();

      await page.goto(thread.url);
      await expect(post(page, tavern.postId)).toBeVisible();
      await expect(post(page, replyId)).toHaveCount(0);
    });

    test('Split a reply into a new thread', async ({ page }) => {
      const title = `${prefix} Split`;
      await page.goto(tavern.thread.url);
      await link(await moderation(page), 'Split Thread').click();
      await page.locator('#id_title').fill(title);
      await page.locator('#id_destination_board').selectOption(tavern.board.id);
      await page.locator('#id_posts').selectOption(tavern.replyId);
      await submit(button(page, 'Split Thread'));
      await expect(heading(page, title)).toBeVisible();
      await expect(post(page, tavern.replyId)).toBeVisible();

      await page.goto(tavern.thread.url);
      await expect(post(page, tavern.postId)).toBeVisible();
      await expect(post(page, tavern.replyId)).toHaveCount(0);
    });

    test('Merge one thread into another', async ({ page }) => {
      const { thread, otherThread } = tavern;
      await page.goto(thread.url);
      await link(await moderation(page), 'Merge Thread').click();
      await page.locator('#id_destination_thread').selectOption(otherThread.id);
      await submit(button(page, 'Merge Thread'));
      await expect(page).toHaveURL(otherThread.url);
      await expect(post(page, tavern.replyId)).toBeVisible();

      // The merged thread now forwards to its destination.
      await page.goto(thread.url);
      await expect(page).toHaveURL(otherThread.url);
      await page.goto(tavern.board.url);
      await expect(page.locator(`#thread-${otherThread.id}`)).toBeVisible();
      await expect(page.locator(`#thread-${thread.id}`)).toHaveCount(0);
    });

    test('Resolve a post report from a member', async ({ page, openAs }) => {
      const reason = `${prefix} report reason`;
      const member = await openAs(MEMBER);
      await member.goto(tavern.thread.url);
      await link(await postMenu(post(member, tavern.postId)), 'Report').click();
      await member.locator('#id_reason').fill(reason);
      await submit(button(member, 'Submit Report'));
      await expect(member).toHaveURL(`${tavern.thread.url}#post-${tavern.postId}`);

      const findReport = () => django<{ id: string; status: string }>(`
from community.models import ForumPostReport
report = ForumPostReport.objects.get(reason=args)
result = {'id': str(report.pk), 'status': report.status}
`, reason);
      const report = await findReport();
      expect(report.status).toBe('OPEN');

      // Reviewing a report has no screen yet, so post to the endpoint directly.
      const url = `/community/reports/${report.id}/review/`;
      const review = { status: 'RESOLVED', resolution_note: 'Reviewed by Playwright' };
      expect((await postForm(member, url, review)).status()).toBe(403);
      await page.goto(tavern.thread.url);
      expect((await postForm(page, url, review)).status()).toBe(302);
      expect((await findReport()).status).toBe('RESOLVED');
    });

    test('Thread creation policy limits who can start threads', async ({ page, openAs }) => {
      const member = await openAs(MEMBER);
      const other = await openAs(OTHER_MEMBER);
      const createUrl = `${tavern.board.url}threads/create/`;

      await editBoard(page, () => page.locator('#id_thread_creation_policy').selectOption('STAFF_ONLY'));
      await member.goto(tavern.board.url);
      await expect(heading(member, tavern.board.name)).toBeVisible();
      await expect(link(member, 'Create Thread')).toHaveCount(0);
      expect(await statusOf(member, createUrl)).toBe(403);

      await editBoard(page, async () => {
        await page.locator('#id_thread_creation_policy').selectOption('TARGETED');
        await page.locator('#id_creation_targets-0-user').selectOption((await users()).testuser01.id);
      });
      await member.reload();
      await expect(link(member, 'Create Thread')).toBeVisible();
      expect(await statusOf(other, createUrl)).toBe(403);
    });

    test('Board visibility hides the board from other members', async ({ page, openAs }) => {
      await editBoard(page, async () => page.locator('#id_targets-0-user').selectOption((await users()).testuser01.id));

      const allowed = await openAs(MEMBER);
      await allowed.goto(TAVERN_URL);
      await link(allowed, tavern.board.name).click();
      await expect(heading(allowed, tavern.board.name)).toBeVisible();

      const denied = await openAs(OTHER_MEMBER);
      await denied.goto(TAVERN_URL);
      await expect(link(denied, tavern.otherBoard.name)).toBeVisible();
      await expect(link(denied, tavern.board.name)).toHaveCount(0);
      expect(await statusOf(denied, tavern.board.url)).toBe(403);
      expect(await statusOf(denied, tavern.thread.url)).toBe(403);
    });
  });
});
