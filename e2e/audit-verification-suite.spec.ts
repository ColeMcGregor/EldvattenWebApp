import type { Locator, Page } from '@playwright/test';
import {
  test, expect, ADMIN, MEMBER, AUDIT_URL,
  AuditTrail, button, django, idFromUrl, link, postForm, removeRecords, statusOf, submit, uniquePrefix, users,
} from './helpers';

// Each test covers one area of the app. Records it creates are removed
// afterwards; the audit history they produced is kept.

let prefix: string;
let audit: AuditTrail;
let memberId: string;
let conversations: string[];
let blocked: boolean;

/** Perform one operation, then check the audit records it produced. */
async function audited(name: string, operation: () => Promise<void>, check: () => Promise<unknown>) {
  await test.step(name, async () => {
    await audit.mark();
    await operation();
    await check();
  });
}

/** Open a page, submit one of its buttons, and expect a single audit record. */
function auditedAction(
  page: Page, url: string, control: string | (() => Promise<Locator>),
  action: string, targetType: string, match: { label?: string; id?: string },
) {
  return audited(`${action} ${targetType}`, async () => {
    await page.goto(url);
    await submit(typeof control === 'string' ? button(page, control) : await control());
  }, () => audit.find(action, targetType, match));
}

async function menuButton(menu: Locator, name: string) {
  await menu.locator('summary').click();
  return button(menu, name);
}

const futureDate = (time: string) =>
  `${new Date(Date.now() + 30 * 86_400_000).toISOString().slice(0, 10)}T${time}`;

test.describe('Audit log', () => {
  test.use({ storageState: ADMIN });
  test.describe.configure({ timeout: 120_000 });

  test.beforeEach(async ({ page }) => {
    prefix = uniquePrefix('Audit');
    audit = new AuditTrail(page);
    memberId = (await users()).testuser01.id;
    conversations = [];
    blocked = false;
  });

  test.afterEach(async () => {
    if (blocked) {
      await django("from messaging.models import UserBlock\nUserBlock.objects.filter(blocker__username='suTest', blocked__username='testuser01').delete()");
    }
    await removeRecords(prefix, conversations);
  });

  test('Actions: create, assign, remove, reassign, and delete', async ({ page }) => {
    const label = `${prefix} Action`;
    const target = page.locator('select[name="targets-0-user"]');
    let url = '';

    await audited('Create and assign', async () => {
      await page.goto('/actions/create/');
      await page.locator('#id_title').fill(label);
      await page.locator('#id_instructions').fill('Audit verification');
      await target.selectOption(memberId);
      await submit(button(page, 'Save Action'));
      url = `/actions/manage/${await idFromUrl(page, /\/actions\/manage\/(\d+)\/$/)}/`;
    }, async () => {
      await audit.find('CREATE', 'Action', { label });
      await audit.find('CREATE', 'ActionTarget', { label });
      await audit.find('ASSIGN', 'ActionAssignment', { label });
    });

    await audited('Edit and remove the assignment', async () => {
      await page.goto(`${url}edit/`);
      await expect(target).toHaveValue(memberId);
      await page.locator('#id_instructions').fill('Audit verification updated');
      await button(page.locator('[data-action-target-row]').first(), 'Remove Target').click();
      await submit(button(page, 'Save Action'));
    }, async () => {
      await audit.find('UPDATE', 'Action', { label });
      await audit.find('REMOVE', 'ActionAssignment', { label });
      await audit.find('DELETE', 'ActionTarget', { label });
    });

    await audited('Reassign', async () => {
      await page.goto(`${url}edit/`);
      await target.selectOption(memberId);
      await submit(button(page, 'Save Action'));
    }, () => audit.find('ASSIGN', 'ActionAssignment', { label }));

    await auditedAction(page, `${url}delete/`, 'Delete Action', 'DELETE', 'Action', { label });
  });

  test('Events: create, invite, withdraw, reinvite, and delete', async ({ page }) => {
    const label = `${prefix} Event`;
    const invitee = page.locator('select[name="invitation-0-user"]');
    let url = '';

    await audited('Create and invite', async () => {
      await page.goto('/events/create/');
      await page.locator('#id_title').fill(label);
      await page.locator('#id_description').fill('Audit verification event');
      await page.locator('#id_start_at').fill(futureDate('12:00'));
      await page.locator('#id_end_at').fill(futureDate('13:00'));
      await page.locator('#id_visibility').selectOption('MEMBERS');
      await invitee.selectOption(memberId);
      await submit(button(page, 'Save Event'));
      url = `/events/${await idFromUrl(page, /\/events\/(\d+)\/$/)}/`;
    }, async () => {
      await audit.find('CREATE', 'event', { label });
      await audit.find('CREATE', 'EventTarget', { label });
      await audit.find('ASSIGN', 'EventInvitation', { label });
    });

    await audited('Edit and withdraw the invitation', async () => {
      await page.goto(`${url}edit/`);
      await expect(invitee).toHaveValue(memberId);
      await page.locator('#id_description').fill('Audit verification event updated');
      await button(page.locator('[data-event-target-formset="invitation"] [data-event-target-row]').first(), 'Remove target').click();
      await submit(button(page, 'Save Event'));
    }, async () => {
      await audit.find('UPDATE', 'event', { label });
      await audit.find('REMOVE', 'EventInvitation', { label });
    });

    await audited('Reinvite', async () => {
      await page.goto(`${url}edit/`);
      await invitee.selectOption(memberId);
      await submit(button(page, 'Save Event'));
    }, () => audit.find('ASSIGN', 'EventInvitation', { label }));

    await auditedAction(page, `${url}delete/`, 'Delete Event', 'DELETE', 'event', { label });
  });

  test('Voting: draft, edit, and delete', async ({ page }) => {
    const label = `${prefix} Vote`;
    let url = '';

    await audited('Create draft', async () => {
      await page.goto('/votes/manage/create/');
      await page.locator('#id_title').fill(label);
      await submit(button(page, 'Save as Draft'));
      url = `/votes/manage/${await idFromUrl(page, /\/votes\/manage\/(\d+)\/$/)}/`;
    }, () => audit.find('CREATE', 'Vote', { label }));

    await audited('Edit draft', async () => {
      await page.goto(`${url}edit/`);
      await page.locator('#id_description').fill('Audit verification draft updated');
      await submit(button(page, 'Save as Draft'));
    }, () => audit.find('UPDATE', 'Vote', { label }));

    await auditedAction(page, `${url}delete/`, 'Delete Vote', 'DELETE', 'Vote', { label });
  });

  test('Voting: open and close', async ({ page }) => {
    const label = `${prefix} Open Vote`;
    let url = '';

    await audited('Create with options and a voter', async () => {
      await page.goto('/votes/manage/create/');
      await page.locator('#id_title').fill(label);
      await page.locator('select[name="approval_rule"]').selectOption('SIMPLE_MAJORITY');
      await page.locator('input[name="options-0-label"]').fill('Yes');
      await page.locator('input[name="options-1-label"]').fill('No');
      await page.locator('select[name="targets-0-user"]').selectOption(memberId);
      await submit(button(page, 'Save as Draft'));
      url = `/votes/manage/${await idFromUrl(page, /\/votes\/manage\/(\d+)\/$/)}/`;
    }, async () => {
      await audit.find('CREATE', 'VoteOption', { label: `${label}: Yes` });
      await audit.find('CREATE', 'VoteEligibilityTarget', { label });
    });

    await audited('Open', async () => {
      await page.goto(url);
      await submit(button(page, 'Open Vote'));
    }, async () => {
      expect((await audit.find('UPDATE', 'Vote', { label })).next).toContain("'OPEN'");
      await audit.find('ASSIGN', 'VoteEligibleUser', { label });
    });

    await audited('Close', async () => {
      await page.goto(url);
      await submit(button(page, 'Close Vote'));
    }, async () => {
      expect((await audit.find('UPDATE', 'Vote', { label })).next).toContain("'CLOSED'");
    });
  });

  test('Resources: create and edit a link', async ({ page }) => {
    const label = `${prefix} Resource`;
    let url = '';

    await audited('Create', async () => {
      await page.goto('/resources/manage/create/');
      await page.locator('#id_title').fill(label);
      await page.locator('#id_resource_type').selectOption('LINK');
      await page.locator('#id_external_url').fill('https://example.com/audit-test');
      await page.locator('#id_visibility').selectOption('MEMBERS');
      await submit(button(page, 'Create Resource'));
      url = `/resources/manage/${await idFromUrl(page, /\/resources\/manage\/(\d+)\/$/)}/`;
    }, () => audit.find('CREATE', 'Resource', { label }));

    await audited('Edit', async () => {
      await page.goto(`${url}edit/`);
      await page.locator('#id_description').fill('Updated by audit verification');
      await submit(button(page, 'Save Changes'));
    }, () => audit.find('UPDATE', 'Resource', { label }));
  });

  test('Announcements: publish to one member, deactivate, and reactivate', async ({ page }) => {
    const label = `${prefix} Announcement`;
    let url = '';
    await audited('Publish', async () => {
      await page.goto('/announcements/create/');
      await page.locator('#id_title').fill(label);
      await page.locator('#id_body').fill('Audit verification announcement');
      await page.locator('#id_audience').selectOption('TARGETED');
      await page.locator('select[name="targets-0-user"]').selectOption(memberId);
      await submit(button(page, 'Publish Announcement'));
      url = `/announcements/manage/${await idFromUrl(page, /\/announcements\/manage\/(\d+)\/$/)}/`;
    }, () => audit.find('CREATE', 'Announcement', { label }));

    for (const [control, action] of [['Deactivate', 'ARCHIVE'], ['Reactivate', 'RESTORE']]) {
      await auditedAction(page, url, async () => {
        page.once('dialog', (dialog) => dialog.accept());
        return button(page, `${control} Announcement`);
      }, action, 'Announcement', { label });
    }
  });

  test('Tavern: manage a category, board, thread, and post', async ({ page }) => {
    const category = `${prefix} Category`;
    const board = `${prefix} Board`;
    const thread = `${prefix} Thread`;
    let categoryId = '';
    let boardUrl = '';
    let threadUrl = '';
    let postId = '';

    await audited('Create category', async () => {
      await page.goto('/community/categories/create/');
      await page.locator('#id_name').fill(category);
      await submit(button(page, 'Create Category'));
    }, async () => {
      categoryId = (await audit.find('CREATE', 'forum category', { label: category })).fields['Target ID'];
    });
    const section = page.locator(`#category-${categoryId}`);
    await audited('Edit category', async () => {
      await page.goto(`/community/categories/${categoryId}/edit/`);
      await page.locator('#id_description').fill('Updated by audit verification');
      await submit(button(page, 'Save Changes'));
    }, () => audit.find('UPDATE', 'forum category', { label: category }));
    await auditedAction(page, '/community/', async () => button(section, 'Archive'), 'ARCHIVE', 'forum category', { label: category });
    await auditedAction(page, '/community/?archived=1', async () => button(section, 'Restore'), 'RESTORE', 'forum category', { label: category });

    await audited('Create board', async () => {
      await page.goto(`/community/categories/${categoryId}/boards/create/`);
      await page.locator('#id_name').fill(board);
      await submit(button(page, 'Create Board'));
      boardUrl = `/community/boards/${await idFromUrl(page, /\/boards\/(\d+)\/$/)}/`;
    }, () => audit.find('CREATE', 'forum board', { label: board }));
    await audited('Edit board', async () => {
      await page.goto(`${boardUrl}edit/`);
      await page.locator('#id_description').fill('Updated by audit verification');
      await submit(button(page, 'Save Changes'));
    }, () => audit.find('UPDATE', 'forum board', { label: board }));
    for (const action of ['Lock', 'Unlock', 'Archive', 'Restore']) {
      await auditedAction(page, boardUrl, `${action} Board`, action.toUpperCase(), 'forum board', { label: board });
    }

    await audited('Create thread', async () => {
      await page.goto(`${boardUrl}threads/create/`);
      await page.locator('#id_title').fill(thread);
      await page.locator('#id_body').fill('Audit verification opening post.');
      await submit(button(page, 'Create Thread'));
      threadUrl = `/community/threads/${await idFromUrl(page, /\/threads\/(\d+)\/$/)}/`;
    }, () => audit.find('CREATE', 'forum thread', { label: thread }));
    await audited('Edit thread', async () => {
      await page.goto(`${threadUrl}edit/`);
      await page.locator('#id_title').fill(`${thread} Edited`);
      await submit(button(page, 'Save Changes'));
    }, () => audit.find('UPDATE', 'forum thread', { label: `${thread} Edited` }));
    for (const action of ['Pin', 'Unpin', 'Lock', 'Unlock']) {
      await auditedAction(page, threadUrl, () => menuButton(page.locator('.forum-moderation-actions'), action),
        action.toUpperCase(), 'forum thread', { label: thread });
    }
    for (const action of ['Archive', 'Restore']) {
      await auditedAction(page, threadUrl, `${action} Thread`, action.toUpperCase(), 'forum thread', { label: thread });
    }

    await audited('Create post', async () => {
      await page.goto(threadUrl);
      await page.locator('#reply #id_body').fill('Audit verification reply.');
      await submit(button(page, 'Post Reply'));
      postId = await idFromUrl(page, /#post-(\d+)$/);
    }, () => audit.find('CREATE', 'forum post', { id: postId }));
    await audited('Edit post', async () => {
      await page.goto(`/community/posts/${postId}/edit/`);
      await page.locator('#id_body').fill('Audit verification reply edited.');
      await submit(button(page, 'Save Changes'));
    }, () => audit.find('UPDATE', 'forum post', { id: postId }));
    for (const action of ['Archive', 'Restore']) {
      await auditedAction(page, threadUrl, () => menuButton(page.locator(`#post-${postId} .forum-post-menu`), action),
        action.toUpperCase(), 'forum post', { id: postId });
    }
  });

  test('Tavern: move, split, and merge threads', async ({ page }) => {
    const ids = await django<Record<string, string>>(`
from accounts.models import User
from community.models import ForumCategory, ForumBoard
from community.services import create_forum_thread, create_forum_post

admin = User.objects.get(username='suTest')
category = ForumCategory.objects.create(name=args + ' Category')
board = ForumBoard.objects.create(category=category, name=args + ' Board')
other = ForumBoard.objects.create(category=category, name=args + ' Other Board')
source = create_forum_thread(user=admin, board=board, title=args + ' Source', body='Opening post.')
reply = create_forum_post(user=admin, thread=source, body='Reply to split.')
target = create_forum_thread(user=admin, board=other, title=args + ' Target', body='Opening post.')
result = {k: str(v.pk) for k, v in dict(other=other, source=source, reply=reply, target=target).items()}
`, prefix);
    const url = `/community/threads/${ids.source}/`;
    const source = `${prefix} Source`;

    await audited('Move', async () => {
      await page.goto(`${url}move/`);
      await page.locator('#id_destination_board').selectOption(ids.other);
      await submit(button(page, 'Move Thread'));
    }, () => audit.find('MOVE', 'forum thread', { label: source }));

    await audited('Split', async () => {
      await page.goto(`${url}split/`);
      await page.locator('#id_title').fill(`${prefix} Split`);
      await page.locator('#id_destination_board').selectOption(ids.other);
      await page.locator('#id_posts').selectOption(ids.reply);
      await submit(button(page, 'Split Thread'));
    }, async () => {
      await audit.find('SPLIT', 'forum thread', { label: source });
      await audit.find('CREATE', 'forum thread', { label: `${prefix} Split` });
      await audit.find('MOVE', 'forum post', { id: ids.reply });
    });

    await audited('Merge', async () => {
      await page.goto(`${url}merge/`);
      await page.locator('#id_destination_thread').selectOption(ids.target);
      await submit(button(page, 'Merge Thread'));
    }, async () => {
      await audit.find('MERGE', 'forum thread', { label: source });
      await audit.find('MERGE', 'forum thread', { label: `${prefix} Target` });
    });
  });

  test('Messaging: converse, block, unblock, and leave', async ({ page }) => {
    let id = '';

    await audited('Start a direct conversation', async () => {
      await page.goto('/messages/');
      await link(page, 'New Conversation').click();
      await page.locator('select[name="participants"]').selectOption(memberId);
      await submit(button(page, 'Start Conversation'));
      id = await idFromUrl(page, /\/messages\/(\d+)\/$/);
      conversations.push(id);
    }, () => audit.find('CREATE', 'conversation', { id }));
    const url = `/messages/${id}/`;

    await audited('Send a message', async () => {
      await page.goto(url);
      await page.locator('.messages-composer-form [name="body"]').fill(`${prefix} message`);
      await submit(button(page, 'Send'));
    }, async () => {
      const record = await audit.find('CREATE', 'message');
      expect(record.fields['Request Path']).toBe(`${url}send/`);
      expect(record.text).not.toContain(`${prefix} message`);
    });

    // These actions are posted directly so the audit check does not depend on
    // the conversation menu's layout.
    const post = (path: string, action: string, type: string, label: string) =>
      audited(`${action} ${type}`, async () => {
        expect((await postForm(page, path)).status()).toBe(302);
      }, () => audit.find(action, type, { label }));

    blocked = true;
    await post(`/messages/block/${memberId}/`, 'CREATE', 'user block', 'suTest blocked testuser01');
    await post(`/messages/unblock/${memberId}/`, 'DELETE', 'user block', 'suTest blocked testuser01');
    blocked = false;
    await post(`${url}leave/`, 'UPDATE', 'conversation participant', `suTest in conversation ${id}`);
  });

  test('Messaging: start a group conversation', async ({ page }) => {
    const label = `${prefix} Group`;
    const classId = await django<string>(
      'from organization.models import CitizenshipClass\nresult = str(CitizenshipClass.objects.create(name=args).pk)',
      `${prefix} Class`,
    );
    await audited('Create group', async () => {
      await page.goto('/messages/');
      await link(page, 'New Conversation').click();
      await button(page, 'Groups').click();
      await page.locator('[data-conversation-form] [name="title"]').fill(label);
      await page.locator('select[name="targets-0-citizenship_class"]').selectOption(classId);
      await submit(button(page, 'Start Conversation'));
    }, () => audit.find('CREATE', 'conversation', { label }));
  });

  test('Django admin: citizenship class changes', async ({ page }) => {
    const list = '/admin/organization/citizenshipclass/';
    const match = { label: `${prefix} Class`, source: 'ADMIN' as const };
    let url = '';

    await audited('Create', async () => {
      await page.goto(`${list}add/`);
      await page.locator('#id_name').fill(match.label);
      await submit(page.locator('input[name="_save"]'));
    }, async () => {
      const record = await audit.find('CREATE', 'Citizenship class', match);
      url = `${list}${record.fields['Target ID']}/`;
    });
    await audited('Edit', async () => {
      await page.goto(`${url}change/`);
      await page.locator('#id_description').fill('Audit verification changed');
      await submit(page.locator('input[name="_save"]'));
    }, () => audit.find('UPDATE', 'Citizenship class', match));
    await auditedAction(page, `${url}delete/`, async () => page.locator('#content form input[type="submit"]'),
      'DELETE', 'Citizenship class', match);
  });

  test('Django admin: account status and roles', async ({ page }) => {
    const match = { label: `${prefix}-account`.toLowerCase(), source: 'ADMIN' as const };
    const role = `${prefix} Role`;
    const roleId = await django<string>(
      'from django.contrib.auth.models import Group\nresult = str(Group.objects.create(name=args).pk)', role,
    );
    const save = page.locator('input[name="_save"]');
    let url = '';

    await audited('Create account', async () => {
      const password = `E2E-only-${Date.now()}-Test!`;
      await page.goto('/admin/accounts/user/add/');
      await page.locator('#id_username').fill(match.label);
      await page.locator('#id_password1').fill(password);
      await page.locator('#id_password2').fill(password);
      await page.locator('#id_account_status').selectOption('PENDING');
      await submit(save);
    }, async () => {
      const record = await audit.find('CREATE', 'user account', match);
      url = `/admin/accounts/user/${record.fields['Target ID']}/change/`;
    });

    for (const [status, action] of [['MEMBER', 'APPROVE'], ['SUSPENDED', 'SUSPEND'], ['MEMBER', 'RESTORE']]) {
      await audited(`${action} account`, async () => {
        await page.goto(url);
        await page.locator('#id_account_status').selectOption(status);
        await submit(save);
      }, () => audit.find(action, 'user account', match));
    }

    await audited('Assign role', async () => {
      await page.goto(url);
      await page.locator('#id_groups_from').selectOption(roleId);
      await page.locator('#id_groups_add').click();
      await submit(save);
    }, async () => {
      expect((await audit.find('ASSIGN', 'application role', match)).next).toContain(role);
    });
    await audited('Remove role', async () => {
      await page.goto(url);
      await page.locator('#id_groups_to').selectOption(roleId);
      await page.locator('#id_groups_remove').click();
      await submit(save);
    }, async () => {
      expect((await audit.find('REMOVE', 'application role', match)).previous).toContain(role);
    });
  });

  test('Filters narrow the log and members cannot open it', async ({ page, openAs }) => {
    await page.goto('/actions/create/');
    await page.locator('#id_title').fill(`${prefix} Filtered`);
    await submit(button(page, 'Save Action'));

    await page.goto(AUDIT_URL);
    await page.locator('#audit-actor').fill('suTest');
    await page.locator('#audit-action').selectOption('CREATE');
    await page.locator('#audit-target-type').fill('Action');
    await page.locator('#audit-source').selectOption('WEB_APP');
    await button(page, 'Apply Filters').click();
    const row = page.locator('.administration-audit-table tbody tr').first();
    await expect(row).toContainText(`${prefix} Filtered`);
    await expect(row).toContainText('Web App');
    await row.getByRole('link', { name: /View audit record/ }).click();
    await expect(page.getByRole('heading', { name: 'Record Summary' })).toBeVisible();

    const member = await openAs(MEMBER);
    expect(await statusOf(member, AUDIT_URL)).toBe(403);
    expect(await statusOf(member, page.url())).toBe(403);
  });
});
