import type { Page } from '@playwright/test';
import {
  test, expect, MEMBER, OTHER_MEMBER, ANONYMOUS,
  button, django, expectLoginRedirect, postForm, postJson, statusOf, submit, uniquePrefix,
} from './helpers';

const FEED_URL = '/accounts/my-eldvatten/?section=notifications';
const SETTINGS_URL = '/accounts/my-eldvatten/?section=settings';
const UNREAD = /(^|\s)unread(\s|$)/;

const run = uniquePrefix('Notifications');
const devicePrefix = `https://example.invalid/${run}/`;

type Fixture = {
  event: number;
  action: number;
  message: number;
  notice: number;
  other: number;
  existingUnread: number[];
  messagePush: boolean;
  pushPromptSeen: boolean;
};

let fixture: Fixture;

const title = (name: string) => `${run} ${name}`;
const item = (page: Page, name: string) => page.locator('.notification-item', { hasText: title(name) });
const filter = (page: Page, name: string) =>
  page.locator('.notification-filter-link').filter({ hasText: new RegExp(`^\\s*${name}\\s*$`) });

async function unreadCount(page: Page): Promise<number> {
  const text = await page.locator('.notification-unread-count').innerText();
  const match = text.match(/(\d+)\s+unread/);
  if (!match) throw new Error(`Unexpected unread count: ${text}`);
  return Number(match[1]);
}

function device(name: string) {
  return {
    endpoint: `${devicePrefix}${name}`,
    keys: { p256dh: 'isolated-public-key', auth: 'isolated-auth-key' },
    device_name: 'Playwright test device',
  };
}

async function registerServiceWorker(page: Page): Promise<string> {
  await page.context().grantPermissions(['notifications']);
  await page.goto(SETTINGS_URL);
  return page.evaluate(async () => {
    await navigator.serviceWorker.register('/service-worker.js', { scope: '/' });
    return (await navigator.serviceWorker.ready).scope;
  });
}

test.describe('Notifications access', () => {
  test.use({ storageState: ANONYMOUS });

  test('Anonymous visitors must sign in', async ({ page }) => {
    for (const url of ['/notifications/', FEED_URL, SETTINGS_URL, '/notifications/push/public-key/']) {
      await expectLoginRedirect(page, url);
    }
    await page.goto('/accounts/login/');
    const response = await postForm(page, '/notifications/push/status/');
    expect(response.status()).toBe(302);
    expect(response.headers().location).toContain('/accounts/login/');
  });
});

test.describe('Notifications', () => {
  // Playwright's WebKit hangs when a page registers a service worker.
  test.use({ storageState: MEMBER, serviceWorkers: 'block' });

  test.beforeAll(async () => {
    fixture = await django<Fixture>(`
from accounts.models import User
from notifications.models import Notification, NotificationPreference

member = User.objects.get(username='testuser01')
other = User.objects.get(username='testuser02')
preference, _ = NotificationPreference.objects.get_or_create(user=member)
existing = list(Notification.objects.filter(user=member, is_read=False).values_list('pk', flat=True))

def create(name, kind, user=member, **extra):
    return Notification.objects.create(
        user=user, notification_type=kind, title=f'{args} {name}', message='Test notification', **extra).pk

result = {
    'event': create('Gathering', 'EVENT', target_url='/events/'),
    'action': create('Chore', 'ACTION', is_read=True),
    'message': create('Letter', 'MESSAGE', target_url='/messages/'),
    'notice': create('Notice', 'SYSTEM'),
    'other': create('Private', 'SYSTEM', user=other),
    'existingUnread': existing,
    'messagePush': preference.message_push,
    'pushPromptSeen': member.push_prompt_seen,
}
`, run);
  });

  test.afterAll(async () => {
    if (!fixture) return;
    await django(`
from accounts.models import User
from notifications.models import Notification, NotificationPreference, PushSubscription

Notification.objects.filter(title__startswith=args['run']).delete()
Notification.objects.filter(pk__in=args['existingUnread']).update(is_read=False, read_at=None)
PushSubscription.objects.filter(endpoint__startswith=args['devicePrefix']).delete()
NotificationPreference.objects.filter(user__username='testuser01').update(message_push=args['messagePush'])
User.objects.filter(username='testuser01').update(push_prompt_seen=args['pushPromptSeen'])
`, { ...fixture, run, devicePrefix });
  });

  test.describe('Feed', () => {
    test.beforeEach(async () => {
      await django(`
from notifications.models import Notification
Notification.objects.filter(title__startswith=args['run']).update(is_read=False, read_at=None)
Notification.objects.filter(pk=args['action']).update(is_read=True)
`, { run, action: fixture.action });
    });

    test('Feed lists only the member\'s own notifications', async ({ page }) => {
      await page.goto('/notifications/');
      await expect(page).toHaveURL(FEED_URL);
      await expect(page.getByRole('heading', { name: 'Notifications', exact: true })).toBeVisible();

      await expect(item(page, 'Gathering')).toHaveClass(UNREAD);
      await expect(item(page, 'Gathering').locator('.notification-item-meta')).toContainText('Event');
      await expect(item(page, 'Letter').locator('.notification-item-meta')).toContainText('Message');
      await expect(item(page, 'Chore')).not.toHaveClass(UNREAD);
      await expect(item(page, 'Private')).toHaveCount(0);
      expect(await unreadCount(page)).toBe(await page.locator('.notification-item.unread').count());
    });

    test('State and type filters narrow the feed', async ({ page }) => {
      await page.goto(FEED_URL);
      await filter(page, 'Unread').click();
      await expect(filter(page, 'Unread')).toHaveClass(/active/);
      await expect(item(page, 'Gathering')).toBeVisible();
      await expect(item(page, 'Chore')).toHaveCount(0);

      await filter(page, 'Message').click();
      await expect(filter(page, 'Message')).toHaveClass(/active/);
      await expect(page).toHaveURL(/state=unread&type=MESSAGE/);
      await expect(item(page, 'Letter')).toBeVisible();
      await expect(item(page, 'Gathering')).toHaveCount(0);

      await page.goto(FEED_URL);
      await filter(page, 'Read').click();
      await expect(filter(page, 'Read')).toHaveClass(/active/);
      await expect(item(page, 'Chore')).toBeVisible();
      await expect(item(page, 'Gathering')).toHaveCount(0);
    });

    test('Opening a notification goes to its destination and marks it read', async ({ page }) => {
      await page.goto(FEED_URL);
      const before = await unreadCount(page);
      await item(page, 'Gathering').locator('a.notification-item-open').click();
      await expect(page).toHaveURL(/\/events\//);

      await page.goto(FEED_URL);
      await expect(item(page, 'Gathering')).not.toHaveClass(UNREAD);
      expect(await unreadCount(page)).toBe(before - 1);
    });

    test('A notification without a destination returns to the same filtered feed', async ({ page }) => {
      const filtered = `${FEED_URL}&state=all&type=SYSTEM`;
      await page.goto(filtered);
      await expect(item(page, 'Notice')).toHaveClass(UNREAD);
      await item(page, 'Notice').locator('a.notification-item-open').click();
      await expect(item(page, 'Notice')).not.toHaveClass(UNREAD);
      await expect(page).toHaveURL(filtered);
    });

    test('An external return address is ignored', async ({ page }) => {
      const next = encodeURIComponent('https://example.invalid/phishing');
      await page.goto(`/notifications/${fixture.notice}/open/?next=${next}`);
      await expect(page).toHaveURL(FEED_URL);
      await expect(item(page, 'Notice')).not.toHaveClass(UNREAD);
    });

    test('Mark Unread restores the unread state and keeps the filters', async ({ page }) => {
      await page.goto(FEED_URL);
      await submit(button(item(page, 'Chore'), 'Mark Unread'));
      await expect(item(page, 'Chore')).toHaveClass(UNREAD);

      await page.goto(`/notifications/${fixture.action}/open/`);
      const filtered = `${FEED_URL}&state=read&type=ACTION`;
      await page.goto(filtered);
      await submit(button(item(page, 'Chore'), 'Mark Unread'));
      await expect(page).toHaveURL(filtered);
      await expect(item(page, 'Chore')).toHaveCount(0);
    });

    test('Mark All Read affects only the current member', async ({ page, openAs }) => {
      const filtered = `${FEED_URL}&state=all&type=EVENT`;
      await page.goto(filtered);
      await submit(button(page, 'Mark All Read'));
      await expect(page).toHaveURL(filtered);
      expect(await unreadCount(page)).toBe(0);
      await expect(button(page, 'Mark All Read')).toHaveCount(0);

      const other = await openAs(OTHER_MEMBER);
      await other.goto(FEED_URL);
      await expect(item(other, 'Private')).toHaveClass(UNREAD);
    });

    test('Another member cannot open or change a notification', async ({ page, openAs }) => {
      const other = await openAs(OTHER_MEMBER);
      await other.goto(FEED_URL);
      await expect(item(other, 'Private')).toBeVisible();
      await expect(item(other, 'Gathering')).toHaveCount(0);

      expect(await statusOf(other, `/notifications/${fixture.event}/open/`)).toBe(404);
      expect((await postForm(other, `/notifications/${fixture.event}/read/`)).status()).toBe(404);
      expect((await postForm(other, `/notifications/${fixture.action}/unread/`)).status()).toBe(404);

      await page.goto(FEED_URL);
      await expect(item(page, 'Gathering')).toHaveClass(UNREAD);
      await expect(item(page, 'Chore')).not.toHaveClass(UNREAD);
    });

    test('Read state cannot be changed with a GET request', async ({ page }) => {
      for (const url of [
        `/notifications/${fixture.event}/read/`,
        `/notifications/${fixture.action}/unread/`,
        '/notifications/read-all/',
      ]) {
        expect(await statusOf(page, url), url).toBe(302);
      }
      await page.goto(FEED_URL);
      await expect(item(page, 'Gathering')).toHaveClass(UNREAD);
      await expect(item(page, 'Chore')).not.toHaveClass(UNREAD);
    });
  });

  test.describe('Settings', () => {
    test('A category preference is saved without changing the others', async ({ page }) => {
      await page.goto(SETTINGS_URL);
      // Firefox and WebKit can leave the device check waiting when service workers are blocked.
      await expect.poll(async () => {
        await page.evaluate(() => {
          (window as any).eldvattenDevicePushEnabled = true;
          document.dispatchEvent(new CustomEvent('eldvatten:device-push-status', {
            detail: { enabled: true },
          }));
        });
        return page.locator('#notification-preference-categories').getAttribute('aria-disabled');
      }).toBe('false');
      const messages = page.locator('#id_message_push');
      const events = page.locator('#id_event_push');
      const before = await messages.isChecked();
      const eventsBefore = await events.isChecked();

      await messages.setChecked(!before);
      await expect(page.locator('#notification-preference-status')).toHaveText('Saved.');
      await page.reload();
      await expect(messages).toBeChecked({ checked: !before });
      await expect(events).toBeChecked({ checked: eventsBefore });

      expect(await statusOf(page, '/notifications/settings/update/')).toBe(405);
    });
  });

  test.describe('Push devices', () => {
    test.beforeEach(async ({ page }) => {
      await page.goto(FEED_URL);
    });

    test('The public key endpoint responds and invalid requests are rejected', async ({ page }) => {
      const key = await page.request.get('/notifications/push/public-key/');
      expect(key.status()).toBe(200);
      expect(await key.json()).toHaveProperty('public_key');

      const invalid: [string, object][] = [
        ['subscribe', { endpoint: '' }],
        ['pause', { endpoint: 'abc', hours: 25 }],
        ['enabled', { endpoint: 'abc', enabled: 'yes' }],
        ['active', { endpoint: 'abc', active: 'yes' }],
      ];
      for (const [action, data] of invalid) {
        expect((await postJson(page, `/notifications/push/${action}/`, data)).status, action).toBe(400);
      }
    });

    test('A device can be registered, disabled, re-enabled, and paused', async ({ page }) => {
      const subscription = device('lifecycle');
      const { endpoint } = subscription;
      const call = (action: string, data: object = {}) =>
        postJson(page, `/notifications/push/${action}/`, { endpoint, ...data });

      expect((await call('subscribe', subscription)).body).toMatchObject({ success: true, created: true });
      expect((await call('subscribe', subscription)).body).toMatchObject({ success: true, created: false });
      expect((await call('status')).body).toMatchObject({ registered: true, enabled: true, active: true });

      expect((await call('active', { active: false })).body).toMatchObject({ active: false });
      expect((await call('active', { active: true })).body).toMatchObject({ active: true });

      expect((await call('enabled', { enabled: false })).body).toMatchObject({ enabled: false, active: false });
      expect((await call('active', { active: true })).status).toBe(409);
      expect((await call('enabled', { enabled: true })).body).toMatchObject({ enabled: true, active: true });

      expect((await call('pause', { hours: 2 })).body.success).toBe(true);
      expect((await call('status')).body.paused).toBe(true);
      expect((await call('pause/reset')).body.success).toBe(true);
      expect((await call('status')).body.paused).toBe(false);
    });

    test('Another member cannot see or change a device', async ({ page, openAs }) => {
      const subscription = device('isolation');
      const { endpoint } = subscription;
      expect((await postJson(page, '/notifications/push/subscribe/', subscription)).status).toBe(200);

      const other = await openAs(OTHER_MEMBER);
      await other.goto(FEED_URL);
      expect((await postJson(other, '/notifications/push/status/', { endpoint })).body.registered).toBe(false);
      expect((await postJson(other, '/notifications/push/enabled/', { endpoint, enabled: false })).status).toBe(404);
      expect((await postJson(page, '/notifications/push/status/', { endpoint })).body.enabled).toBe(true);
    });
  });

  test.describe('Service worker', () => {
    test.use({ serviceWorkers: 'allow' });
    test.skip(({ browserName }) => browserName !== 'chromium',
      'Playwright supports push subscriptions and service worker inspection only in Chromium.');

    test('A device without a subscription is offered push notifications', async ({ page }) => {
      // Headless Chromium always reports notifications as denied.
      await page.addInitScript(() => {
        Object.defineProperty(Notification, 'permission', { get: () => 'default' });
      });
      await page.goto(SETTINGS_URL);
      await expect(page.locator('#device-push-status')).toContainText('not enabled on this device');
      await expect(page.locator('#enable-device-push-button')).toBeVisible();
      await expect(page.locator('#disable-device-push-button')).toBeHidden();
    });

    test('Clicking a push notification opens its destination and focuses the window', async ({ page }) => {
      expect(await registerServiceWorker(page)).toBe(new URL('/', page.url()).href);
      await expect.poll(() => page.context().serviceWorkers().length).toBeGreaterThan(0);

      // A synthetic event cannot focus a real window, so only the window is stubbed.
      const result = await page.context().serviceWorkers()[0].evaluate(async () => {
        const clients = (self as any).clients;
        const original = clients.matchAll;
        const outcome = { navigations: [] as string[], focused: false, closed: false };
        const pending: Promise<unknown>[] = [];
        clients.matchAll = async () => [{
          navigate: async (url: string) => { outcome.navigations.push(url); },
          focus: async () => { outcome.focused = true; },
        }];
        try {
          const event = new Event('notificationclick');
          Object.defineProperties(event, {
            notification: { value: { data: { target_url: '/events/' }, close: () => { outcome.closed = true; } } },
            waitUntil: { value: (promise: Promise<unknown>) => pending.push(promise) },
          });
          self.dispatchEvent(event);
          await Promise.all(pending);
          return outcome;
        } finally {
          clients.matchAll = original;
        }
      });
      expect(result).toEqual({ navigations: ['/events/'], focused: true, closed: true });
    });

    test('A delivered push message asks the browser to show a notification', async ({ page }) => {
      await registerServiceWorker(page);
      await expect.poll(() => page.context().serviceWorkers().length).toBeGreaterThan(0);
      const worker = page.context().serviceWorkers()[0];
      // Headless Chromium does not keep shown notifications, so record the request.
      await worker.evaluate(() => {
        const scope = self as any;
        scope.shown = [];
        scope.registration.showNotification = async (title: string, options: NotificationOptions) => {
          scope.shown.push({ title, body: options.body, target: options.data?.target_url });
        };
      });

      const cdp = await page.context().newCDPSession(page);
      const origin = new URL(page.url()).origin;
      let registrationId = '';
      cdp.on('ServiceWorker.workerRegistrationUpdated', ({ registrations }) => {
        const found = registrations.find((r) => r.scopeURL === `${origin}/` && !r.isDeleted);
        if (found) registrationId = found.registrationId;
      });
      await cdp.send('ServiceWorker.enable');
      await expect.poll(() => registrationId).not.toBe('');

      const pushTitle = title('Push');
      await cdp.send('ServiceWorker.deliverPushMessage', {
        origin,
        registrationId,
        data: JSON.stringify({ title: pushTitle, message: 'Push delivered', target_url: '/events/' }),
      });
      await expect.poll(() => worker.evaluate(() => (self as any).shown))
        .toEqual([{ title: pushTitle, body: 'Push delivered', target: '/events/' }]);
    });
  });
});
