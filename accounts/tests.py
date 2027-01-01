
import re
from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core import mail
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import URLResolver, get_resolver, reverse
from django.utils import timezone
from django.utils.html import escape
from django.utils.formats import date_format

from accounts.forms import (
    AccountSettingsForm,
    AccountStatusForm,
    RegistrationForm,
)
from accounts.models import AccountStatus, PasswordResetThrottle
from accounts.my_eldvatten import get_posts_context, get_todo_context
from accounts.needs_attention import get_needs_attention_items
from accounts.services import (
    ACCOUNT_ENTRY_ROUTES,
    LIMITED_ACCOUNT_ROUTES,
    PASSWORD_RESET_EMAIL_LIMIT,
    PASSWORD_RESET_IP_LIMIT,
    PENDING_ACCOUNT_ROUTES,
    REJECTED_ACCOUNT_ROUTES,
    RESTRICTED_ACCOUNT_ROUTES,
    change_account_status,
    get_allowed_account_statuses,
    get_membership_approvers,
    register_account,
    set_account_active,
    set_account_groups,
)
from administration.permissions import can_access_administration
from audit.models import AuditLog
from community.services import user_is_forum_moderator
from events.models import Event
from events.services import can_view_event
from accounts.directory import (
    DIRECTORY_SEARCH_MAX_LENGTH,
    DIRECTORY_SEARCH_MAX_TERMS,
    filter_directory_members,
    visible_directory_members,
)
from community.models import (
    ForumBoard,
    ForumBoardTarget,
    ForumCategory,
    ForumPost,
    ForumThread,
    ForumThreadTarget,
)
from notifications.models import Notification
from notifications.services import create_notifications
from voting.models import Vote, VoteEligibleUser
from messaging.models import UserBlock


User = get_user_model()


class MyEldvattenPostsTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.member = User.objects.create_user(
            username="posts_member",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        cls.other_member = User.objects.create_user(
            username="posts_other_member",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        cls.category = ForumCategory.objects.create(
            name="Posts Test Category",
        )

        cls.board = ForumBoard.objects.create(
            category=cls.category,
            name="Posts Test Board",
        )

        cls.thread = ForumThread.objects.create(
            board=cls.board,
            title="Member Discussion Thread",
            created_by=cls.member,
        )

        cls.post = ForumPost.objects.create(
            thread=cls.thread,
            author=cls.member,
            body="Unique member message for My Posts tests.",
        )

    def posts_response(self, user=None, user_agent=""):
        self.client.force_login(user or self.member)

        response = self.client.get(
            reverse("my_eldvatten") + "?section=posts",
            HTTP_USER_AGENT=user_agent,
        )

        self.assertEqual(response.status_code, 200)
        return response

    def visible_post_ids(self, response):
        return {
            post.pk
            for post in response.context["my_posts"]
        }

    def assert_post_hidden(self, response, post):
        self.assertNotIn(
            post.pk,
            self.visible_post_ids(response),
        )
        self.assertNotContains(response, escape(post.body))

    def archive(self, object_to_archive):
        object_to_archive.archived_at = timezone.now()
        object_to_archive.save(update_fields=["archived_at"])

    def test_desktop_renders_post_and_direct_link(self):
        response = self.posts_response()

        self.assertTemplateUsed(
            response,
            "accounts/my_eldvatten_desktop.html",
        )
        self.assertTemplateUsed(
            response,
            "accounts/my_eldvatten/posts.html",
        )
        self.assertEqual(
            self.visible_post_ids(response),
            {self.post.pk},
        )
        self.assertContains(response, self.category.name)
        self.assertContains(response, self.board.name)
        self.assertContains(response, self.thread.title)
        self.assertContains(response, escape(self.post.body))
        self.assertContains(
            response,
            reverse(
                "community:thread_detail",
                args=[self.thread.pk],
            ) + f"#post-{self.post.pk}",
        )

    def test_replies_to_other_members_threads_are_included(self):
        other_thread = ForumThread.objects.create(
            board=self.board,
            title="Another Member's Discussion",
            created_by=self.other_member,
        )
        reply = ForumPost.objects.create(
            thread=other_thread,
            author=self.member,
            body="Unique reply to another member's thread.",
        )

        response = self.posts_response()

        self.assertEqual(
            self.visible_post_ids(response),
            {self.post.pk, reply.pk},
        )
        self.assertContains(response, escape(reply.body))

    def test_other_members_posts_are_excluded(self):
        other_post = ForumPost.objects.create(
            thread=self.thread,
            author=self.other_member,
            body="Different author private test content.",
        )

        response = self.posts_response()

        self.assert_post_hidden(response, other_post)
        self.assertIn(self.post.pk, self.visible_post_ids(response))

    def test_posts_are_ordered_newest_first(self):
        older_date = timezone.now() - timedelta(days=2)
        ForumPost.objects.filter(pk=self.post.pk).update(
            created_at=older_date,
        )
        newer_post = ForumPost.objects.create(
            thread=self.thread,
            author=self.member,
            body="Newer member post body.",
        )

        response = self.posts_response()

        self.assertEqual(
            [post.pk for post in response.context["my_posts"]],
            [newer_post.pk, self.post.pk],
        )

    def test_archived_post_is_excluded(self):
        self.archive(self.post)
        self.assert_post_hidden(self.posts_response(), self.post)

    def test_post_in_archived_thread_is_excluded(self):
        self.archive(self.thread)
        self.assert_post_hidden(self.posts_response(), self.post)

    def test_post_in_archived_board_is_excluded(self):
        self.archive(self.board)
        self.assert_post_hidden(self.posts_response(), self.post)

    def test_post_in_archived_category_is_excluded(self):
        self.archive(self.category)
        self.assert_post_hidden(self.posts_response(), self.post)

    def test_thread_target_restricts_own_posts(self):
        ForumThreadTarget.objects.create(
            thread=self.thread,
            user=self.other_member,
        )

        self.assert_post_hidden(self.posts_response(), self.post)

    def test_board_target_restricts_own_posts(self):
        ForumBoardTarget.objects.create(
            board=self.board,
            user=self.other_member,
        )

        self.assert_post_hidden(self.posts_response(), self.post)

    def test_thread_target_including_member_allows_post(self):
        ForumThreadTarget.objects.create(
            thread=self.thread,
            user=self.other_member,
        )
        ForumThreadTarget.objects.create(
            thread=self.thread,
            user=self.member,
        )

        self.assertIn(
            self.post.pk,
            self.visible_post_ids(self.posts_response()),
        )

    def test_updated_thread_targets_change_visibility(self):
        ForumThreadTarget.objects.create(
            thread=self.thread,
            user=self.other_member,
        )

        self.assert_post_hidden(self.posts_response(), self.post)

        ForumThreadTarget.objects.filter(thread=self.thread).delete()
        response = self.posts_response()

        self.assertIn(
            self.post.pk,
            self.visible_post_ids(response),
        )

    def test_suspended_member_does_not_see_own_posts(self):
        self.member.account_status = AccountStatus.SUSPENDED
        self.member.save(update_fields=["account_status"])

        self.assertEqual(get_posts_context(self.member)["my_posts"], [])

    def test_pending_member_cannot_see_own_posts(self):
        pending_user = User.objects.create_user(
            username="posts_pending_member",
            password="test-password",
            account_status=AccountStatus.PENDING,
        )
        ForumPost.objects.create(
            thread=self.thread,
            author=pending_user,
            body="Pending member's own forum post.",
        )

        self.assertEqual(get_posts_context(pending_user)["my_posts"], [])

    def test_empty_state_is_displayed_without_posts(self):
        self.post.delete()
        response = self.posts_response()

        self.assertEqual(response.context["my_posts"], [])
        self.assertContains(
            response,
            "You have no accessible posts to display.",
        )

    def test_edited_post_displays_edit_date(self):
        self.post.edited_at = timezone.now()
        self.post.save(update_fields=["edited_at"])

        response = self.posts_response()

        self.assertContains(
            response,
            "Edited " + date_format(
                timezone.localtime(self.post.edited_at),
                "M j, Y",
            ),
        )

    def test_mobile_uses_the_same_posts_template(self):
        response = self.posts_response(
            user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0)",
        )

        self.assertTemplateUsed(
            response,
            "accounts/my_eldvatten_mobile.html",
        )
        self.assertTemplateUsed(
            response,
            "accounts/my_eldvatten/posts.html",
        )
        self.assertContains(response, escape(self.post.body))

    def test_anonymous_user_is_redirected(self):
        response = self.client.get(
            reverse("my_eldvatten") + "?section=posts",
        )

        self.assertEqual(response.status_code, 302)


class DirectorySearchHardeningTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user(
            username="directory_search_viewer",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        cls.target = User.objects.create_user(
            username="directory_search_target",
            password="test-password",
            display_name="Amber Birch Cedar Delta Ember Fir Grove Hazel",
            account_status=AccountStatus.MEMBER,
        )

        cls.hidden = User.objects.create_user(
            username="directory_search_hidden",
            password="test-password",
            display_name="HiddenDirectorySentinel",
            account_status=AccountStatus.PENDING,
        )

        cls.blocked = User.objects.create_user(
            username="directory_search_blocked",
            password="test-password",
            display_name="BlockedDirectorySentinel",
            account_status=AccountStatus.MEMBER,
        )

    def directory_url(self):
        return reverse("directory:index")

    def search(self, query):
        self.client.force_login(self.viewer)
        return self.client.get(self.directory_url(), {"q": query})

    def test_search_uses_at_most_eight_terms(self):
        query = (
            "Amber Birch Cedar Delta Ember Fir Grove Hazel "
            "NonexistentNinthTerm"
        )
        results = filter_directory_members(
            visible_directory_members(self.viewer),
            search=query,
        )
        self.assertEqual(DIRECTORY_SEARCH_MAX_TERMS, 8)
        self.assertIn(self.target, results)

    def test_search_enforces_character_limit_in_service(self):
        query = "Amber" + (" " * 150) + "Nonexistent"
        results = filter_directory_members(
            visible_directory_members(self.viewer),
            search=query,
        )
        self.assertEqual(DIRECTORY_SEARCH_MAX_LENGTH, 100)
        self.assertIn(self.target, results)

    def test_http_search_limits_displayed_query_length(self):
        query = "Amber" + (" " * 150) + "Nonexistent"
        response = self.search(query)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["search_query"], query.strip()[:100])
        self.assertIn(
            self.target,
            response.context["directory_members"],
        )

    def test_sql_metacharacters_are_treated_as_search_text(self):
        user = User.objects.create_user(
            username="directory_apostrophe",
            display_name="O'Reilly SQL --",
            account_status=AccountStatus.MEMBER,
        )
        response = self.search("O'Reilly")
        self.assertEqual(response.status_code, 200)
        self.assertIn(user, response.context["directory_members"])
        self.assertNotIn(
            self.target,
            response.context["directory_members"],
        )

    def test_unicode_search(self):
        user = User.objects.create_user(
            username="directory_unicode",
            display_name="Zoë",
            account_status=AccountStatus.MEMBER,
        )
        response = self.search("Zoë")
        self.assertEqual(response.status_code, 200)
        self.assertIn(user, response.context["directory_members"])

    def test_search_excludes_pending_accounts(self):
        response = self.search("HiddenDirectorySentinel")
        self.assertNotIn(
            self.hidden,
            response.context["directory_members"],
        )

    def test_search_excludes_blocked_accounts(self):
        UserBlock.objects.create(
            blocker=self.viewer,
            blocked=self.blocked,
        )
        response = self.search("BlockedDirectorySentinel")
        self.assertNotIn(
            self.blocked,
            response.context["directory_members"],
        )

    def test_search_excludes_users_blocking_the_viewer(self):
        UserBlock.objects.create(
            blocker=self.blocked,
            blocked=self.viewer,
        )
        response = self.search("BlockedDirectorySentinel")
        self.assertNotIn(
            self.blocked,
            response.context["directory_members"],
        )

    def test_nonmember_cannot_access_directory_search(self):
        response = self.client.get(
            self.directory_url(),
            {"q": "Amber"},
        )
        self.assertNotEqual(response.status_code, 200)


class AccountManagementTestBase(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.administrator = User.objects.create_superuser(
            username="account_admin",
            email="admin@example.com",
            password="test-password",
        )

        cls.approver = User.objects.create_user(
            username="account_approver",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        cls.manager = User.objects.create_user(
            username="account_manager",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        cls.member = User.objects.create_user(
            username="account_member",
            display_name="Test Member",
            email="member@example.com",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        cls.pending = User.objects.create_user(
            username="account_pending",
            password="test-password",
            account_status=AccountStatus.PENDING,
        )

        cls.staff = User.objects.create_user(
            username="account_staff",
            password="test-password",
            account_status=AccountStatus.MEMBER,
            is_staff=True,
        )

        cls.other_administrator = (
            User.objects.create_superuser(
                username="account_other_admin",
                email="otheradmin@example.com",
                password="test-password",
            )
        )

        cls.approval_permission = Permission.objects.get(
            content_type__app_label="accounts",
            codename="approve_membership",
        )

        cls.management_permission = Permission.objects.get(
            content_type__app_label="accounts",
            codename="change_user",
        )

        cls.approver.user_permissions.add(
            cls.approval_permission,
        )

        cls.manager.user_permissions.add(
            cls.management_permission,
        )

        cls.first_group = Group.objects.create(
            name="Accounts Test Role One",
        )

        cls.second_group = Group.objects.create(
            name="Accounts Test Role Two",
        )

    def setUp(self):
        self.factory = RequestFactory()

    def make_request(self, actor):
        request = self.factory.post(
            "/administration/accounts/members/",
        )

        request.user = actor

        return request

    def detail_url(self, account):
        return reverse(
            "administration:account_detail",
            kwargs={
                "user_id": account.pk,
            },
        )

    def login_as(self, user):
        self.client.force_login(user)

    def change_status(
        self,
        *,
        actor,
        account,
        status,
    ):
        return change_account_status(
            account=account,
            status=status,
            request=self.make_request(actor),
        )

    def post_status(self, account, status):
        return self.client.post(
            self.detail_url(account),
            {
                "action": "status",
                "account_status": status,
            },
        )


class AccountStatusPermissionTests(
    AccountManagementTestBase
):

    def test_approver_can_approve_pending_account(self):
        result = self.change_status(
            actor=self.approver,
            account=self.pending,
            status=AccountStatus.MEMBER,
        )

        self.pending.refresh_from_db()

        self.assertEqual(
            result.account_status,
            AccountStatus.MEMBER,
        )

        self.assertEqual(
            self.pending.account_status,
            AccountStatus.MEMBER,
        )

    def test_approver_can_reject_pending_account(self):
        self.change_status(
            actor=self.approver,
            account=self.pending,
            status=AccountStatus.REJECTED,
        )

        self.pending.refresh_from_db()

        self.assertEqual(
            self.pending.account_status,
            AccountStatus.REJECTED,
        )

    def test_approver_cannot_disable_pending_account(self):
        with self.assertRaises(PermissionDenied):
            self.change_status(
                actor=self.approver,
                account=self.pending,
                status=AccountStatus.DISABLED,
            )

        self.pending.refresh_from_db()

        self.assertEqual(
            self.pending.account_status,
            AccountStatus.PENDING,
        )

    def test_approver_cannot_suspend_member(self):
        with self.assertRaises(PermissionDenied):
            self.change_status(
                actor=self.approver,
                account=self.member,
                status=AccountStatus.SUSPENDED,
            )

        self.member.refresh_from_db()

        self.assertEqual(
            self.member.account_status,
            AccountStatus.MEMBER,
        )

    def test_manager_can_suspend_member(self):
        self.change_status(
            actor=self.manager,
            account=self.member,
            status=AccountStatus.SUSPENDED,
        )

        self.member.refresh_from_db()

        self.assertEqual(
            self.member.account_status,
            AccountStatus.SUSPENDED,
        )

    def test_manager_can_restore_suspended_member(self):
        self.member.account_status = (
            AccountStatus.SUSPENDED
        )

        self.member.save(
            update_fields=["account_status"],
        )

        self.change_status(
            actor=self.manager,
            account=self.member,
            status=AccountStatus.MEMBER,
        )

        self.member.refresh_from_db()

        self.assertEqual(
            self.member.account_status,
            AccountStatus.MEMBER,
        )

    def test_manager_can_return_rejected_to_pending(self):
        self.pending.account_status = (
            AccountStatus.REJECTED
        )

        self.pending.save(
            update_fields=["account_status"],
        )

        self.change_status(
            actor=self.manager,
            account=self.pending,
            status=AccountStatus.PENDING,
        )

        self.pending.refresh_from_db()

        self.assertEqual(
            self.pending.account_status,
            AccountStatus.PENDING,
        )

    def test_manager_can_disable_member(self):
        self.change_status(
            actor=self.manager,
            account=self.member,
            status=AccountStatus.DISABLED,
        )

        self.member.refresh_from_db()

        self.assertEqual(
            self.member.account_status,
            AccountStatus.DISABLED,
        )

    def test_invalid_transition_is_rejected(self):
        with self.assertRaises(PermissionDenied):
            self.change_status(
                actor=self.administrator,
                account=self.pending,
                status=AccountStatus.SUSPENDED,
            )

        self.pending.refresh_from_db()

        self.assertEqual(
            self.pending.account_status,
            AccountStatus.PENDING,
        )

    def test_ordinary_member_cannot_change_status(self):
        with self.assertRaises(PermissionDenied):
            self.change_status(
                actor=self.member,
                account=self.pending,
                status=AccountStatus.MEMBER,
            )

        self.pending.refresh_from_db()

        self.assertEqual(
            self.pending.account_status,
            AccountStatus.PENDING,
        )

    def test_manager_cannot_modify_staff_account(self):
        with self.assertRaises(PermissionDenied):
            self.change_status(
                actor=self.manager,
                account=self.staff,
                status=AccountStatus.SUSPENDED,
            )

        self.staff.refresh_from_db()

        self.assertEqual(
            self.staff.account_status,
            AccountStatus.MEMBER,
        )

    def test_administrator_can_modify_staff_account(self):
        self.change_status(
            actor=self.administrator,
            account=self.staff,
            status=AccountStatus.SUSPENDED,
        )

        self.staff.refresh_from_db()

        self.assertEqual(
            self.staff.account_status,
            AccountStatus.SUSPENDED,
        )

    def test_administrator_cannot_modify_self(self):
        with self.assertRaises(PermissionDenied):
            self.change_status(
                actor=self.administrator,
                account=self.administrator,
                status=AccountStatus.DISABLED,
            )

    def test_administrator_cannot_modify_superuser(self):
        with self.assertRaises(PermissionDenied):
            self.change_status(
                actor=self.administrator,
                account=self.other_administrator,
                status=AccountStatus.DISABLED,
            )

    def test_no_op_status_change_creates_no_audit(self):
        original_count = AuditLog.objects.count()

        self.change_status(
            actor=self.manager,
            account=self.member,
            status=AccountStatus.MEMBER,
        )

        self.assertEqual(
            AuditLog.objects.count(),
            original_count,
        )

    def test_approval_creates_correct_audit_record(self):
        self.change_status(
            actor=self.approver,
            account=self.pending,
            status=AccountStatus.MEMBER,
        )

        log = AuditLog.objects.get(
            target_type="user account",
            target_id=str(self.pending.pk),
            action=AuditLog.Action.APPROVE,
        )

        self.assertEqual(
            log.actor,
            self.approver,
        )

        self.assertEqual(
            log.old_value["account_status"],
            AccountStatus.PENDING,
        )

        self.assertEqual(
            log.new_value["account_status"],
            AccountStatus.MEMBER,
        )

    def test_suspension_creates_correct_audit_record(self):
        self.change_status(
            actor=self.manager,
            account=self.member,
            status=AccountStatus.SUSPENDED,
        )

        log = AuditLog.objects.get(
            target_type="user account",
            target_id=str(self.member.pk),
            action=AuditLog.Action.SUSPEND,
        )

        self.assertEqual(
            log.new_value["account_status"],
            AccountStatus.SUSPENDED,
        )


class AccountStatusFormTests(
    AccountManagementTestBase
):

    def test_approver_sees_only_approval_choices(self):
        form = AccountStatusForm(
            instance=self.pending,
            actor=self.approver,
        )

        choices = {
            value
            for value, label
            in form.fields["account_status"].choices
        }

        self.assertEqual(
            choices,
            {
                AccountStatus.MEMBER,
                AccountStatus.REJECTED,
            },
        )

    def test_manager_sees_permitted_transitions(self):
        form = AccountStatusForm(
            instance=self.member,
            actor=self.manager,
        )

        choices = {
            value
            for value, label
            in form.fields["account_status"].choices
        }

        self.assertEqual(
            choices,
            {
                AccountStatus.SUSPENDED,
                AccountStatus.DISABLED,
            },
        )

    def test_staff_account_has_no_choices_for_manager(self):
        form = AccountStatusForm(
            instance=self.staff,
            actor=self.manager,
        )

        self.assertEqual(
            list(
                form.fields["account_status"].choices
            ),
            [],
        )

    def test_unauthorized_status_fails_form_validation(self):
        form = AccountStatusForm(
            data={
                "account_status":
                    AccountStatus.DISABLED,
            },
            instance=self.pending,
            actor=self.approver,
        )

        self.assertFalse(form.is_valid())

        self.assertIn(
            "account_status",
            form.errors,
        )

    def test_service_rejects_forbidden_status_independently(self):
        allowed = get_allowed_account_statuses(
            actor=self.approver,
            account=self.member,
        )

        self.assertEqual(allowed, set())

        with self.assertRaises(PermissionDenied):
            self.change_status(
                actor=self.approver,
                account=self.member,
                status=AccountStatus.DISABLED,
            )


class AccountActivationTests(
    AccountManagementTestBase
):

    def test_full_admin_can_deactivate_account(self):
        set_account_active(
            account=self.member,
            is_active=False,
            request=self.make_request(
                self.administrator
            ),
        )

        self.member.refresh_from_db()

        self.assertFalse(self.member.is_active)

        self.assertTrue(
            AuditLog.objects.filter(
                target_type="user account",
                target_id=str(self.member.pk),
                new_value__is_active=False,
            ).exists()
        )

    def test_full_admin_can_reactivate_account(self):
        self.member.is_active = False
        self.member.save(
            update_fields=["is_active"],
        )

        set_account_active(
            account=self.member,
            is_active=True,
            request=self.make_request(
                self.administrator
            ),
        )

        self.member.refresh_from_db()

        self.assertTrue(self.member.is_active)

    def test_manager_cannot_deactivate_account(self):
        with self.assertRaises(PermissionDenied):
            set_account_active(
                account=self.member,
                is_active=False,
                request=self.make_request(
                    self.manager
                ),
            )

        self.member.refresh_from_db()

        self.assertTrue(self.member.is_active)

    def test_approver_cannot_deactivate_account(self):
        with self.assertRaises(PermissionDenied):
            set_account_active(
                account=self.member,
                is_active=False,
                request=self.make_request(
                    self.approver
                ),
            )

    def test_administrator_cannot_deactivate_self(self):
        with self.assertRaises(PermissionDenied):
            set_account_active(
                account=self.administrator,
                is_active=False,
                request=self.make_request(
                    self.administrator
                ),
            )

    def test_administrator_cannot_deactivate_superuser(self):
        with self.assertRaises(PermissionDenied):
            set_account_active(
                account=self.other_administrator,
                is_active=False,
                request=self.make_request(
                    self.administrator
                ),
            )

    def test_unchanged_activation_does_not_create_audit(self):
        original_count = AuditLog.objects.count()

        set_account_active(
            account=self.member,
            is_active=True,
            request=self.make_request(
                self.administrator
            ),
        )

        self.assertEqual(
            AuditLog.objects.count(),
            original_count,
        )


class AccountGroupManagementTests(
    AccountManagementTestBase
):

    def test_full_admin_can_assign_group(self):
        set_account_groups(
            account=self.member,
            groups=[self.first_group],
            request=self.make_request(
                self.administrator
            ),
        )

        self.assertTrue(
            self.member.groups.filter(
                pk=self.first_group.pk,
            ).exists()
        )

        self.assertTrue(
            AuditLog.objects.filter(
                target_type="application role",
                target_id=str(self.member.pk),
                action=AuditLog.Action.ASSIGN,
            ).exists()
        )

    def test_full_admin_can_remove_group(self):
        self.member.groups.add(
            self.first_group
        )

        set_account_groups(
            account=self.member,
            groups=[],
            request=self.make_request(
                self.administrator
            ),
        )

        self.assertFalse(
            self.member.groups.filter(
                pk=self.first_group.pk,
            ).exists()
        )

        self.assertTrue(
            AuditLog.objects.filter(
                target_type="application role",
                target_id=str(self.member.pk),
                action=AuditLog.Action.REMOVE,
            ).exists()
        )

    def test_manager_cannot_assign_group(self):
        with self.assertRaises(PermissionDenied):
            set_account_groups(
                account=self.member,
                groups=[self.first_group],
                request=self.make_request(
                    self.manager
                ),
            )

        self.assertFalse(
            self.member.groups.exists()
        )

    def test_approver_cannot_assign_group(self):
        with self.assertRaises(PermissionDenied):
            set_account_groups(
                account=self.member,
                groups=[self.first_group],
                request=self.make_request(
                    self.approver
                ),
            )

    def test_administrator_cannot_change_own_groups(self):
        with self.assertRaises(PermissionDenied):
            set_account_groups(
                account=self.administrator,
                groups=[self.first_group],
                request=self.make_request(
                    self.administrator
                ),
            )

    def test_administrator_cannot_change_superuser_groups(self):
        with self.assertRaises(PermissionDenied):
            set_account_groups(
                account=self.other_administrator,
                groups=[self.first_group],
                request=self.make_request(
                    self.administrator
                ),
            )

    def test_invalid_group_is_rejected(self):
        invalid_group = Group(
            pk=999999,
            name="Nonexistent Role",
        )

        with self.assertRaises(PermissionDenied):
            set_account_groups(
                account=self.member,
                groups=[invalid_group],
                request=self.make_request(
                    self.administrator
                ),
            )

        self.assertFalse(
            self.member.groups.exists()
        )

    def test_group_changes_do_not_set_staff_or_superuser(self):
        set_account_groups(
            account=self.member,
            groups=[self.first_group],
            request=self.make_request(
                self.administrator
            ),
        )

        self.member.refresh_from_db()

        self.assertFalse(self.member.is_staff)
        self.assertFalse(self.member.is_superuser)

    def test_unchanged_groups_do_not_create_audit(self):
        self.member.groups.add(
            self.first_group
        )

        original_count = AuditLog.objects.count()

        set_account_groups(
            account=self.member,
            groups=[self.first_group],
            request=self.make_request(
                self.administrator
            ),
        )

        self.assertEqual(
            AuditLog.objects.count(),
            original_count,
        )


class AccountManagementViewTests(
    AccountManagementTestBase
):

    def test_anonymous_directory_access_redirects(self):
        response = self.client.get(
            reverse("administration:account_list")
        )

        self.assertEqual(
            response.status_code,
            302,
        )

    def test_member_cannot_access_management(self):
        self.login_as(self.member)

        response = self.client.get(
            reverse("administration:account_list")
        )

        self.assertEqual(
            response.status_code,
            403,
        )

    def test_approver_can_access_directory(self):
        self.login_as(self.approver)

        response = self.client.get(
            reverse("administration:account_list")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertTemplateUsed(
            response,
            "administration/accounts.html",
        )

    def test_manager_can_access_account_detail(self):
        self.login_as(self.manager)

        response = self.client.get(
            self.detail_url(self.pending)
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertTemplateUsed(
            response,
            "administration/account_detail.html",
        )

    def test_member_cannot_access_account_detail(self):
        self.login_as(self.member)

        response = self.client.get(
            self.detail_url(self.pending)
        )

        self.assertEqual(
            response.status_code,
            403,
        )

    def test_directory_search_finds_username(self):
        self.login_as(self.administrator)

        response = self.client.get(
            reverse("administration:account_list"),
            {
                "search": "account_pending",
            },
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        account_ids = {
            account.pk
            for account in response.context["accounts"]
        }

        self.assertIn(
            self.pending.pk,
            account_ids,
        )

        self.assertNotIn(
            self.member.pk,
            account_ids,
        )

    def test_directory_search_finds_email(self):
        self.login_as(self.administrator)

        response = self.client.get(
            reverse("administration:account_list"),
            {
                "search": "member@example.com",
            },
        )

        account_ids = {
            account.pk
            for account in response.context["accounts"]
        }

        self.assertEqual(
            account_ids,
            {self.member.pk},
        )

    def test_directory_search_treats_sql_metacharacters_as_text(self):
        self.login_as(self.administrator)
        response = self.client.get(
            reverse("administration:account_list"),
            {"search": "' OR 1=1 --"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["accounts"]), [])

  
    def test_directory_search_limits_input_to_150_characters(self):
        self.login_as(self.administrator)

        username = "a" * 150

        matching_user = User.objects.create_user(
            username=username,
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        query = username + "EXTRA_UNSEARCHED_TEXT"

        response = self.client.get(
            reverse("administration:account_list"),
            {
                "search": query,
            },
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            response.context["filters"]["search"],
            username,
        )

        account_ids = {
            account.pk
            for account in response.context["accounts"]
        }

        self.assertIn(
            matching_user.pk,
            account_ids,
        )


    def test_directory_search_handles_unicode(self):
        self.member.display_name = "Renée"
        self.member.save(update_fields=["display_name"])
        self.login_as(self.administrator)

        response = self.client.get(
            reverse("administration:account_list"),
            {"search": "Renée"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            [account.pk for account in response.context["accounts"]],
            [self.member.pk],
        )

    def test_directory_filters_pending_accounts(self):
        self.login_as(self.administrator)

        response = self.client.get(
            reverse("administration:account_list"),
            {
                "status": AccountStatus.PENDING,
            },
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertTrue(
            all(
                account.account_status
                == AccountStatus.PENDING
                for account in response.context["accounts"]
            )
        )

    def test_directory_filters_superusers(self):
        self.login_as(self.administrator)

        response = self.client.get(
            reverse("administration:account_list"),
            {
                "role": "superuser",
            },
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertTrue(
            all(
                account.is_superuser
                for account in response.context["accounts"]
            )
        )

    def test_directory_paginates_accounts(self):
        User.objects.bulk_create([
            User(
                username=f"pagination_user_{index}",
                account_status=AccountStatus.MEMBER,
            )
            for index in range(30)
        ])

        self.login_as(self.administrator)

        response = self.client.get(
            reverse("administration:account_list")
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            len(response.context["accounts"]),
            25,
        )

        self.assertTrue(
            response.context["page"].has_next()
        )

    def test_approver_can_approve_through_http(self):
        self.login_as(self.approver)

        response = self.post_status(
            self.pending,
            AccountStatus.MEMBER,
        )

        self.assertEqual(
            response.status_code,
            302,
        )

        self.pending.refresh_from_db()

        self.assertEqual(
            self.pending.account_status,
            AccountStatus.MEMBER,
        )

    def test_approver_cannot_disable_through_http(self):
        self.login_as(self.approver)

        response = self.post_status(
            self.pending,
            AccountStatus.DISABLED,
        )

        self.assertNotEqual(
            response.status_code,
            302,
        )

        self.pending.refresh_from_db()

        self.assertEqual(
            self.pending.account_status,
            AccountStatus.PENDING,
        )

    def test_member_cannot_submit_status_change(self):
        self.login_as(self.member)

        response = self.post_status(
            self.pending,
            AccountStatus.MEMBER,
        )

        self.assertEqual(
            response.status_code,
            403,
        )

        self.pending.refresh_from_db()

        self.assertEqual(
            self.pending.account_status,
            AccountStatus.PENDING,
        )

    def test_manager_cannot_submit_activation_change(self):
        self.login_as(self.manager)

        response = self.client.post(
            self.detail_url(self.member),
            {
                "action": "activation",
                "is_active": "",
            },
        )

        self.assertEqual(
            response.status_code,
            403,
        )

        self.member.refresh_from_db()

        self.assertTrue(self.member.is_active)

    def test_manager_cannot_submit_group_change(self):
        self.login_as(self.manager)

        response = self.client.post(
            self.detail_url(self.member),
            {
                "action": "groups",
                "groups": [
                    str(self.first_group.pk),
                ],
            },
        )

        self.assertEqual(
            response.status_code,
            403,
        )

        self.assertFalse(
            self.member.groups.exists()
        )

    def test_full_admin_can_update_activation_through_http(self):
        self.login_as(self.administrator)

        response = self.client.post(
            self.detail_url(self.member),
            {
                "action": "activation",
            },
        )

        self.assertEqual(
            response.status_code,
            302,
        )

        self.member.refresh_from_db()

        self.assertFalse(self.member.is_active)

    def test_full_admin_can_assign_role_through_http(self):
        self.login_as(self.administrator)

        response = self.client.post(
            self.detail_url(self.member),
            {
                "action": "groups",
                "groups": [
                    str(self.first_group.pk),
                ],
            },
        )

        self.assertEqual(
            response.status_code,
            302,
        )

        self.assertTrue(
            self.member.groups.filter(
                pk=self.first_group.pk,
            ).exists()
        )

    def test_unknown_management_action_is_rejected(self):
        self.login_as(self.administrator)

        response = self.client.post(
            self.detail_url(self.member),
            {
                "action": "unknown",
            },
        )

        self.assertEqual(
            response.status_code,
            403,
        )

    def test_account_detail_displays_audit_history(self):
        self.change_status(
            actor=self.manager,
            account=self.member,
            status=AccountStatus.SUSPENDED,
        )

        self.login_as(self.administrator)

        response = self.client.get(
            self.detail_url(self.member)
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertEqual(
            len(
                response.context[
                    "account_audit_logs"
                ]
            ),
            1,
        )

    def test_delegated_approver_cannot_view_audit_history(self):
        self.change_status(
            actor=self.manager,
            account=self.member,
            status=AccountStatus.SUSPENDED,
        )

        self.login_as(self.approver)

        response = self.client.get(
            self.detail_url(self.member)
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertFalse(
            response.context[
                "account_audit_logs"
            ]
        )


class RegistrationNotificationTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.approval_permission = Permission.objects.get(
            content_type__app_label="accounts",
            codename="approve_membership",
        )

        cls.direct_approver = User.objects.create_user(
            username="registration_direct_approver",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        cls.direct_approver.user_permissions.add(
            cls.approval_permission,
        )

        cls.group_approver = User.objects.create_user(
            username="registration_group_approver",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        cls.approval_group = Group.objects.create(
            name="Registration Approval Group",
        )

        cls.approval_group.permissions.add(
            cls.approval_permission,
        )

        cls.group_approver.groups.add(
            cls.approval_group,
        )

        cls.administrator = User.objects.create_superuser(
            username="registration_administrator",
            email="registration_admin@example.com",
            password="test-password",
        )

        cls.ordinary_member = User.objects.create_user(
            username="registration_ordinary_member",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

        cls.inactive_approver = User.objects.create_user(
            username="registration_inactive_approver",
            password="test-password",
            account_status=AccountStatus.MEMBER,
            is_active=False,
        )

        cls.inactive_approver.user_permissions.add(
            cls.approval_permission,
        )

    def registration_data(self, username="new_registration"):
        return {
            "username": username,
            "display_name": "New Applicant",
            "email": f"{username}@example.com",
            "password1": "Violet!82Harbor#Falcon",
            "password2": "Violet!82Harbor#Falcon",
        }

    def register_using_service(
        self,
        username="new_registration",
    ):
        form = RegistrationForm(
            data=self.registration_data(username),
        )

        self.assertTrue(
            form.is_valid(),
            form.errors,
        )

        return register_account(
            form=form,
        )

    def test_direct_approver_is_selected(self):
        approver_ids = set(
            get_membership_approvers().values_list(
                "pk",
                flat=True,
            )
        )

        self.assertIn(
            self.direct_approver.pk,
            approver_ids,
        )

    def test_group_approver_is_selected(self):
        approver_ids = set(
            get_membership_approvers().values_list(
                "pk",
                flat=True,
            )
        )

        self.assertIn(
            self.group_approver.pk,
            approver_ids,
        )

    def test_superuser_is_selected(self):
        approver_ids = set(
            get_membership_approvers().values_list(
                "pk",
                flat=True,
            )
        )

        self.assertIn(
            self.administrator.pk,
            approver_ids,
        )

    def test_ordinary_member_is_not_selected(self):
        approver_ids = set(
            get_membership_approvers().values_list(
                "pk",
                flat=True,
            )
        )

        self.assertNotIn(
            self.ordinary_member.pk,
            approver_ids,
        )

    def test_inactive_approver_is_not_selected(self):
        approver_ids = set(
            get_membership_approvers().values_list(
                "pk",
                flat=True,
            )
        )

        self.assertNotIn(
            self.inactive_approver.pk,
            approver_ids,
        )

    def test_multiple_permissions_do_not_duplicate_approver(self):
        self.direct_approver.groups.add(
            self.approval_group,
        )

        approver_ids = list(
            get_membership_approvers().values_list(
                "pk",
                flat=True,
            )
        )

        self.assertEqual(
            approver_ids.count(
                self.direct_approver.pk
            ),
            1,
        )

    def test_registration_creates_notifications_for_approvers(self):
        account = self.register_using_service()

        notifications = Notification.objects.filter(
            source_type="User",
            source_id=str(account.pk),
        )

        recipient_ids = set(
            notifications.values_list(
                "user_id",
                flat=True,
            )
        )

        self.assertEqual(
            recipient_ids,
            {
                self.direct_approver.pk,
                self.group_approver.pk,
                self.administrator.pk,
            },
        )

        self.assertEqual(
            notifications.count(),
            3,
        )

    def test_registration_notification_has_correct_destination(self):
        account = self.register_using_service()

        notification = Notification.objects.get(
            user=self.direct_approver,
            source_type="User",
            source_id=str(account.pk),
        )

        self.assertEqual(
            notification.notification_type,
            Notification.Type.SYSTEM,
        )

        self.assertEqual(
            notification.title,
            "New Membership Registration",
        )

        self.assertIn(
            account.username,
            notification.message,
        )

        self.assertEqual(
            notification.target_url,
            reverse(
                "administration:account_detail",
                kwargs={
                    "user_id": account.pk,
                },
            ),
        )

    def test_registration_notification_is_not_duplicated(self):
        self.direct_approver.groups.add(
            self.approval_group,
        )

        account = self.register_using_service()

        self.assertEqual(
            Notification.objects.filter(
                user=self.direct_approver,
                source_type="User",
                source_id=str(account.pk),
            ).count(),
            1,
        )

    def test_registration_creates_pending_account(self):
        account = self.register_using_service()

        self.assertEqual(
            account.account_status,
            AccountStatus.PENDING,
        )

        self.assertTrue(
            User.objects.filter(
                pk=account.pk,
                account_status=AccountStatus.PENDING,
            ).exists()
        )

    
    def test_registration_endpoint_creates_notifications(self):
        response = self.client.post(
            reverse("register"),
            self.registration_data(
                "registration_endpoint_user"
            ),
        )

        if response.status_code != 302:
            self.fail(
                f"Registration returned HTTP "
                f"{response.status_code}. "
                f"Form errors: "
                f"{response.context['form'].errors}"
            )

        account = User.objects.get(
            username="registration_endpoint_user",
        )

        self.assertRedirects(
            response,
            reverse("notification_setup"),
            fetch_redirect_response=False,
        )

        self.assertEqual(
            account.account_status,
            AccountStatus.PENDING,
        )

        self.assertEqual(
            Notification.objects.filter(
                source_type="User",
                source_id=str(account.pk),
            ).count(),
            3,
        )

    def test_invalid_registration_creates_no_notifications(self):
        data = self.registration_data(
            "invalid_registration"
        )

        data["password2"] = (
            "DifferentPassword123!"
        )

        response = self.client.post(
            reverse("register"),
            data,
        )

        self.assertEqual(
            response.status_code,
            200,
        )

        self.assertFalse(
            User.objects.filter(
                username="invalid_registration",
            ).exists()
        )

        self.assertEqual(
            Notification.objects.count(),
            0,
        )

    def test_notification_failure_rolls_back_registration(self):
        form = RegistrationForm(
            data=self.registration_data(
                "rollback_registration"
            ),
        )

        self.assertTrue(
            form.is_valid(),
            form.errors,
        )

        with patch(
            "accounts.services.create_notifications",
            side_effect=RuntimeError(
                "Notification persistence failed."
            ),
        ):
            with self.assertRaises(RuntimeError):
                register_account(
                    form=form,
                )

        self.assertFalse(
            User.objects.filter(
                username="rollback_registration",
            ).exists()
        )

        self.assertEqual(
            Notification.objects.count(),
            0,
        )


class CommunityNameTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.member = User.objects.create_user(
            username="community_member",
            password="test-password",
            first_name="Personal",
            last_name="Identity",
            display_name="Display Identity",
            eldvatten_name="EldVatten Identity",
            account_status=AccountStatus.MEMBER,
        )

    def test_eldvatten_name_takes_precedence(self):
        self.assertEqual(
            self.member.community_name,
            "EldVatten Identity",
        )

    def test_eldvatten_name_is_trimmed_for_display(self):
        self.member.eldvatten_name = "  EldVatten Identity  "
        self.assertEqual(
            self.member.community_name,
            "EldVatten Identity",
        )

    def test_display_name_fallback(self):
        self.member.eldvatten_name = "   "
        self.assertEqual(
            self.member.community_name,
            "Display Identity",
        )

    def test_personal_name_fallback(self):
        self.member.eldvatten_name = ""
        self.member.display_name = "   "
        self.assertEqual(
            self.member.community_name,
            "Personal Identity",
        )

    def test_username_fallback(self):
        self.member.eldvatten_name = ""
        self.member.display_name = ""
        self.member.first_name = ""
        self.member.last_name = ""
        self.assertEqual(
            self.member.community_name,
            "community_member",
        )

    def test_name_changes_do_not_change_account_identity(self):
        pk = self.member.pk
        username = self.member.username
        self.member.eldvatten_name = "Another EldVatten Identity"
        self.member.save(update_fields=["eldvatten_name"])
        self.member.refresh_from_db()
        self.assertEqual(self.member.pk, pk)
        self.assertEqual(self.member.username, username)
        self.assertEqual(
            self.member.community_name,
            "Another EldVatten Identity",
        )


class CommunityNameAccountSettingsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.member = User.objects.create_user(
            username="settings_community_member",
            password="test-password",
            first_name="Personal",
            last_name="Identity",
            display_name="Display Identity",
            account_status=AccountStatus.MEMBER,
        )

    def test_settings_form_exposes_both_names_but_not_username(self):
        form = AccountSettingsForm(instance=self.member)
        self.assertEqual(
            tuple(form.fields),
            (
                "display_name",
                "eldvatten_name",
                "time_zone",
                "profile_image",
                "remove_profile_image",
            ),
        )

    def test_settings_form_trims_eldvatten_name(self):
        form = AccountSettingsForm(
            data={
                "display_name": "Display Identity",
                "eldvatten_name": "  Community Identity  ",
            },
            instance=self.member,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.member.refresh_from_db()
        self.assertEqual(
            self.member.eldvatten_name,
            "Community Identity",
        )

    def test_blank_eldvatten_name_is_allowed(self):
        form = AccountSettingsForm(
            data={
                "display_name": "Display Identity",
                "eldvatten_name": "   ",
            },
            instance=self.member,
        )
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        self.member.refresh_from_db()
        self.assertEqual(self.member.eldvatten_name, "")
        self.assertEqual(
            self.member.community_name,
            "Display Identity",
        )

    def test_account_settings_update_changes_only_editable_names(self):
        self.client.force_login(self.member)
        response = self.client.post(
            reverse("my_eldvatten_account_update"),
            {
                "display_name": "Updated Display",
                "eldvatten_name": "Updated Community",
                "username": "attempted_username_change",
                "first_name": "Attempted",
            },
        )
        self.assertRedirects(
            response,
            reverse("my_eldvatten") + "?section=settings",
            fetch_redirect_response=False,
        )
        self.member.refresh_from_db()
        self.assertEqual(self.member.display_name, "Updated Display")
        self.assertEqual(self.member.eldvatten_name, "Updated Community")
        self.assertEqual(self.member.first_name, "Personal")
        self.assertEqual(self.member.last_name, "Identity")
        self.assertEqual(self.member.username, "settings_community_member")

    def test_settings_update_requires_authentication(self):
        response = self.client.post(
            reverse("my_eldvatten_account_update"),
            {
                "display_name": "Unauthorized",
                "eldvatten_name": "Unauthorized",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.member.refresh_from_db()
        self.assertEqual(self.member.eldvatten_name, "")

    def test_settings_update_rejects_get(self):
        self.client.force_login(self.member)
        response = self.client.get(
            reverse("my_eldvatten_account_update")
        )
        self.assertEqual(response.status_code, 405)

    def test_profile_shows_community_and_personal_display_names(self):
        self.member.eldvatten_name = "Community Identity"
        self.member.save(update_fields=["eldvatten_name"])
        self.client.force_login(self.member)
        response = self.client.get(
            reverse("my_eldvatten") + "?section=profile"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Community Identity")
        self.assertContains(response, "Display Identity")

    def test_community_name_is_escaped_in_profile(self):
        self.member.eldvatten_name = "<script>alert(1)</script>"
        self.member.save(update_fields=["eldvatten_name"])
        self.client.force_login(self.member)
        response = self.client.get(
            reverse("my_eldvatten") + "?section=profile"
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, escape(self.member.eldvatten_name))
        self.assertNotContains(response, self.member.eldvatten_name)


class CommunityNameDirectoryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user(
            username="community_directory_viewer",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )
        cls.community_member = User.objects.create_user(
            username="community_directory_member",
            password="test-password",
            display_name="Zebra Display",
            eldvatten_name="Amber Community",
            account_status=AccountStatus.MEMBER,
        )
        cls.display_member = User.objects.create_user(
            username="community_directory_display",
            password="test-password",
            display_name="Birch Display",
            account_status=AccountStatus.MEMBER,
        )
        cls.full_name_member = User.objects.create_user(
            username="community_directory_full",
            password="test-password",
            first_name="Cedar",
            last_name="Personal",
            account_status=AccountStatus.MEMBER,
        )
        cls.hidden_member = User.objects.create_user(
            username="community_directory_hidden",
            password="test-password",
            eldvatten_name="Hidden Community Sentinel",
            account_status=AccountStatus.PENDING,
        )

    def test_directory_search_matches_eldvatten_name(self):
        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse("directory:index"),
            {"q": "Amber Community"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            self.community_member,
            response.context["directory_members"],
        )
        self.assertNotIn(
            self.display_member,
            response.context["directory_members"],
        )

    def test_directory_search_still_matches_ordinary_name(self):
        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse("directory:index"),
            {"q": "Zebra Display"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(
            self.community_member,
            response.context["directory_members"],
        )

    def test_directory_order_uses_community_fallback(self):
        user_ids = list(
            visible_directory_members(self.viewer).values_list(
                "pk", flat=True
            )
        )
        ordered_ids = [
            self.community_member.pk,
            self.display_member.pk,
            self.full_name_member.pk,
            self.viewer.pk,
        ]
        self.assertEqual(user_ids, ordered_ids)

    def test_directory_renders_community_name_and_username(self):
        self.client.force_login(self.viewer)
        response = self.client.get(reverse("directory:index"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Amber Community")
        self.assertContains(response, self.community_member.username)

    def test_pending_account_is_hidden_even_if_name_matches(self):
        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse("directory:index"),
            {"q": "Hidden Community Sentinel"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(
            self.hidden_member,
            response.context["directory_members"],
        )

    def test_blocked_community_name_is_not_searchable(self):
        UserBlock.objects.create(
            blocker=self.viewer,
            blocked=self.community_member,
        )
        self.client.force_login(self.viewer)
        response = self.client.get(
            reverse("directory:index"),
            {"q": "Amber Community"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(
            self.community_member,
            response.context["directory_members"],
        )


class CommunityNameRegistrationTests(TestCase):
    def test_registration_does_not_require_eldvatten_name(self):
        data = {
            "username": "optional_community_registration",
            "display_name": "New Applicant",
            "email": "optional_community@example.com",
            "password1": "Violet!82Harbor#Falcon",
            "password2": "Violet!82Harbor#Falcon",
        }
        form = RegistrationForm(data=data)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertNotIn("eldvatten_name", form.fields)
        account = form.save()
        self.assertEqual(account.eldvatten_name, "")
        self.assertEqual(account.community_name, "New Applicant")


class PasswordResetTests(TestCase):
    old_password = "Copper!41Meadow#Otter"
    new_password = "Violet!82Harbor#Falcon"

    @classmethod
    def setUpTestData(cls):
        cls.member = User.objects.create_user(
            username="reset_member",
            email="reset.member@example.com",
            password=cls.old_password,
            account_status=AccountStatus.MEMBER,
        )

    def setUp(self):
        self.request_url = reverse("password_reset")
        self.done_url = reverse("password_reset_done")

    def request_reset(self, email=None, ip="203.0.113.10"):
        return self.client.post(
            self.request_url,
            {"email": email or self.member.email},
            REMOTE_ADDR=ip,
        )

    def reset_path(self, message=None):
        message = message or mail.outbox[-1]
        match = re.search(
            r"https?://[^/\s]+(/accounts/password-reset/\S+)",
            message.body,
        )
        self.assertIsNotNone(match)
        return match.group(1)

    def open_reset_form(self):
        self.request_reset()
        response = self.client.get(self.reset_path())
        self.assertEqual(response.status_code, 302)
        return response["Location"]

    def submit_password(self, url, password=None, confirmation=None):
        password = password or self.new_password
        return self.client.post(
            url,
            {
                "new_password1": password,
                "new_password2": confirmation or password,
            },
            REMOTE_ADDR="203.0.113.20",
        )

    def set_status(self, status, **fields):
        User.objects.filter(pk=self.member.pk).update(
            account_status=status,
            **fields,
        )

    def assert_password_unchanged(self):
        self.member.refresh_from_db()
        self.assertTrue(self.member.check_password(self.old_password))

    def assert_invalid_link(self, response):
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context["validlink"])
        self.assertContains(response, "Link No Longer Valid")

    def test_login_page_links_to_password_reset(self):
        response = self.client.get(reverse("login"))
        self.assertContains(response, f'href="{self.request_url}"')

        response = self.client.get(self.request_url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "form-input")

    def test_member_can_reset_password(self):
        response = self.request_reset()
        self.assertRedirects(response, self.done_url)

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.to, [self.member.email])
        self.assertEqual(message.from_email, settings.DEFAULT_FROM_EMAIL)
        self.assertEqual(message.subject, "Reset your EldVatten password")
        self.assertIn(self.member.username, message.body)

        form_url = self.client.get(self.reset_path())["Location"]
        self.assertTrue(form_url.endswith("/set-password/"))
        self.assertContains(
            self.client.get(form_url),
            self.member.username,
        )

        response = self.submit_password(form_url)
        self.assertRedirects(
            response,
            reverse("password_reset_complete"),
        )
        self.assertNotIn("_auth_user_id", self.client.session)

        self.assertFalse(
            self.client.login(
                username=self.member.username,
                password=self.old_password,
            )
        )
        self.assertTrue(
            self.client.login(
                username=self.member.username,
                password=self.new_password,
            )
        )

    def test_reset_ends_existing_sessions(self):
        other_client = Client()
        other_client.force_login(self.member)

        self.submit_password(self.open_reset_form())

        response = other_client.get(reverse("my_eldvatten"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response["Location"])

    def test_completed_reset_is_audited_without_secrets(self):
        self.assertRedirects(self.request_reset(), self.done_url)
        self.assertFalse(AuditLog.objects.exists())

        form_url = self.client.get(self.reset_path())["Location"]
        self.submit_password(form_url)

        log = AuditLog.objects.get()
        self.assertEqual(log.actor, self.member)
        self.assertEqual(log.action, AuditLog.Action.UPDATE)
        self.assertEqual(log.target_type, "user account")
        self.assertEqual(log.target_id, str(self.member.pk))
        self.assertEqual(log.ip_address, "203.0.113.20")
        self.assertEqual(log.new_value, {"password": "reset"})
        self.assertTrue(log.request_path.endswith("/set-password/"))

    def test_reset_rolls_back_when_audit_fails(self):
        form_url = self.open_reset_form()

        with patch(
            "accounts.services.record_audit_event",
            side_effect=RuntimeError("audit failed"),
        ):
            with self.assertRaises(RuntimeError):
                self.submit_password(form_url)

        self.assert_password_unchanged()

    def test_unknown_email_gets_same_response(self):
        response = self.request_reset("nobody@example.com")
        self.assertRedirects(response, self.done_url)
        self.assertEqual(len(mail.outbox), 0)

    def test_eligible_statuses_receive_email(self):
        for status in (
            AccountStatus.PENDING,
            AccountStatus.MEMBER,
            AccountStatus.SUSPENDED,
        ):
            with self.subTest(status=status):
                mail.outbox.clear()
                self.set_status(status)
                self.request_reset()
                self.assertEqual(len(mail.outbox), 1)

    def test_ineligible_accounts_receive_no_email(self):
        cases = (
            (AccountStatus.REJECTED, True),
            (AccountStatus.DISABLED, True),
            (AccountStatus.MEMBER, False),
        )

        for status, is_active in cases:
            with self.subTest(status=status, is_active=is_active):
                self.set_status(status, is_active=is_active)
                self.assertRedirects(self.request_reset(), self.done_url)
                self.assertEqual(len(mail.outbox), 0)

    def test_link_stops_working_when_account_becomes_ineligible(self):
        form_url = self.open_reset_form()
        self.set_status(AccountStatus.DISABLED)

        self.assert_invalid_link(self.client.get(self.reset_path()))
        self.assert_invalid_link(self.submit_password(form_url))
        self.assert_password_unchanged()

    def test_eligibility_is_rechecked_when_saving(self):
        form_url = self.open_reset_form()
        self.set_status(AccountStatus.DISABLED)

        with patch(
            "accounts.views.can_reset_password",
            return_value=True,
        ):
            response = self.submit_password(form_url)

        self.assert_invalid_link(response)
        self.assert_password_unchanged()
        self.assertFalse(AuditLog.objects.exists())

    def test_shared_email_sends_one_link_per_account(self):
        User.objects.create_user(
            username="reset_sibling",
            email="Reset.Member@example.com",
            password=self.old_password,
            account_status=AccountStatus.MEMBER,
        )

        self.request_reset()

        self.assertEqual(len(mail.outbox), 2)
        bodies = "".join(message.body for message in mail.outbox)
        self.assertIn("Username: reset_member", bodies)
        self.assertIn("Username: reset_sibling", bodies)

    def test_link_cannot_be_reused(self):
        form_url = self.open_reset_form()
        self.submit_password(form_url)

        self.assert_invalid_link(self.client.get(self.reset_path()))
        self.assert_invalid_link(self.client.get(form_url))

    def test_link_expires_after_one_hour(self):
        self.assertEqual(settings.PASSWORD_RESET_TIMEOUT, 3600)
        self.request_reset()
        path = self.reset_path()

        with patch.object(
            PasswordResetTokenGenerator,
            "_now",
            return_value=datetime.now() + timedelta(minutes=59),
        ):
            self.assertEqual(self.client.get(path).status_code, 302)

        with patch.object(
            PasswordResetTokenGenerator,
            "_now",
            return_value=datetime.now() + timedelta(minutes=61),
        ):
            self.assert_invalid_link(self.client.get(path))

    def test_tampered_link_is_rejected(self):
        self.request_reset()
        path = self.reset_path()[:-1] + "x/"
        self.assert_invalid_link(self.client.get(path))

    def test_invalid_new_password_is_rejected(self):
        form_url = self.open_reset_form()

        response = self.submit_password(form_url, password="123")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)

        response = self.submit_password(
            form_url,
            confirmation="Different!77Lantern#Heron",
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)

        self.assert_password_unchanged()

    def test_email_limit_applies_across_ips_and_casing(self):
        for index in range(PASSWORD_RESET_EMAIL_LIMIT):
            self.request_reset(ip=f"203.0.113.{index + 1}")

        response = self.request_reset(
            self.member.email.upper(),
            ip="198.51.100.1",
        )

        self.assertContains(
            response,
            "Too many password reset requests.",
            status_code=429,
        )
        self.assertEqual(len(mail.outbox), PASSWORD_RESET_EMAIL_LIMIT)

    def test_email_limit_also_applies_to_unknown_addresses(self):
        for _ in range(PASSWORD_RESET_EMAIL_LIMIT):
            self.request_reset("nobody@example.com")

        response = self.request_reset("nobody@example.com")
        self.assertEqual(response.status_code, 429)

    def test_ip_limit_applies_across_addresses(self):
        for index in range(PASSWORD_RESET_IP_LIMIT):
            self.request_reset(f"person{index}@example.com")

        self.assertEqual(self.request_reset().status_code, 429)
        self.assertEqual(len(mail.outbox), 0)

        self.assertRedirects(
            self.request_reset(ip="198.51.100.1"),
            self.done_url,
        )

    def test_limit_resets_and_old_records_are_removed(self):
        for _ in range(PASSWORD_RESET_EMAIL_LIMIT):
            self.request_reset()

        PasswordResetThrottle.objects.update(
            window_started_at=timezone.now() - timedelta(hours=1),
        )
        PasswordResetThrottle.objects.create(
            identifier="stale",
            request_count=1,
            window_started_at=timezone.now() - timedelta(days=2),
        )

        self.assertRedirects(self.request_reset(), self.done_url)
        self.assertFalse(
            PasswordResetThrottle.objects.filter(
                identifier="stale",
            ).exists()
        )
        for quota in PasswordResetThrottle.objects.all():
            self.assertNotIn("example.com", quota.identifier)
            self.assertNotIn("203.0.113", quota.identifier)

    def test_https_links_follow_configuration(self):
        with override_settings(PASSWORD_RESET_USE_HTTPS=True):
            self.request_reset()
        self.assertIn("https://testserver/", mail.outbox[-1].body)

        with override_settings(PASSWORD_RESET_USE_HTTPS=False):
            self.request_reset()
        self.assertIn("http://testserver/", mail.outbox[-1].body)

    def test_delivery_failure_is_logged_and_hidden(self):
        with patch(
            "django.core.mail.EmailMultiAlternatives.send",
            side_effect=OSError("smtp unavailable"),
        ):
            with self.assertLogs("django.contrib.auth", "ERROR"):
                response = self.request_reset()

        self.assertRedirects(response, self.done_url)


class TimeZoneTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.organizer = User.objects.create_superuser(
            username="zone_organizer",
            password="test-password",
            account_status=AccountStatus.MEMBER,
            time_zone="America/Los_Angeles",
        )
        cls.reader = User.objects.create_user(
            username="zone_reader",
            password="test-password",
            account_status=AccountStatus.MEMBER,
        )

    def registration_data(self, **extra):
        return {
            "username": "zone_applicant",
            "display_name": "Zone Applicant",
            "email": "zone.applicant@example.com",
            "password1": "Violet!82Harbor#Falcon",
            "password2": "Violet!82Harbor#Falcon",
            **extra,
        }

    def create_event(self, start_at, hours=1):
        return Event.objects.create(
            title="Zone Event",
            start_at=start_at,
            end_at=start_at + timedelta(hours=hours),
            organizer=self.organizer,
            visibility=Event.Visibility.PUBLIC,
        )

    def view_as(self, zone, url, params=None):
        User.objects.filter(pk=self.reader.pk).update(time_zone=zone)
        self.client.force_login(self.reader)
        return self.client.get(url, params or {})

    def detail_url(self, event):
        return reverse("events:event_detail", args=[event.pk])

    def post_event(self, start, end):
        data = {
            "title": "Pacific Event",
            "start_at": start,
            "end_at": end,
            "visibility": Event.Visibility.PUBLIC,
        }
        for prefix in ("invitation", "visibility"):
            data.update({
                f"{prefix}-TOTAL_FORMS": "0",
                f"{prefix}-INITIAL_FORMS": "0",
                f"{prefix}-MIN_NUM_FORMS": "0",
                f"{prefix}-MAX_NUM_FORMS": "1000",
            })
        self.client.force_login(self.organizer)
        return self.client.post(reverse("events:event_create"), data)

    def test_new_accounts_default_to_eastern(self):
        self.assertEqual(self.reader.time_zone, "America/New_York")

        form = RegistrationForm(data=self.registration_data())
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().time_zone, "America/New_York")

    def test_registration_saves_chosen_zone(self):
        response = self.client.get(reverse("register"))
        self.assertContains(response, 'name="time_zone"')
        self.assertContains(
            response,
            '<option value="America/New_York" selected>',
        )

        form = RegistrationForm(
            data=self.registration_data(time_zone="Europe/Berlin"),
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().time_zone, "Europe/Berlin")

    def test_settings_update_and_preserve_zone(self):
        self.client.force_login(self.reader)
        url = reverse("my_eldvatten_account_update")

        response = self.client.get(
            reverse("my_eldvatten"),
            {"section": "settings"},
        )
        self.assertContains(response, 'name="time_zone"')

        self.client.post(url, {"time_zone": "Asia/Tokyo"})
        self.reader.refresh_from_db()
        self.assertEqual(self.reader.time_zone, "Asia/Tokyo")

        self.client.post(url, {"display_name": "Reader"})
        self.reader.refresh_from_db()
        self.assertEqual(self.reader.time_zone, "Asia/Tokyo")

    def test_invalid_zone_is_rejected(self):
        form = AccountSettingsForm(
            data={"time_zone": "Mars/Olympus"},
            instance=self.reader,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("time_zone", form.errors)

        self.reader.time_zone = "Mars/Olympus"
        with self.assertRaises(ValidationError):
            self.reader.full_clean()

    def test_time_entered_in_one_zone_is_shown_in_another(self):
        response = self.post_event("2099-01-15T17:00", "2099-01-15T18:00")
        self.assertEqual(response.status_code, 302)

        event = Event.objects.get(title="Pacific Event")
        self.assertEqual(
            event.start_at,
            datetime(2099, 1, 16, 1, 0, tzinfo=dt_timezone.utc),
        )
        self.assertContains(self.client.get(response.url), "5:00 PM PST")

        response = self.view_as("America/New_York", self.detail_url(event))
        self.assertContains(response, "8:00 PM EST")

    def test_labels_follow_zone_and_daylight_saving(self):
        winter = self.create_event(
            datetime(2099, 1, 15, 17, 0, tzinfo=dt_timezone.utc),
        )
        summer = self.create_event(
            datetime(2099, 7, 15, 17, 0, tzinfo=dt_timezone.utc),
        )
        cases = (
            ("America/Denver", "10:00 AM MST", "11:00 AM MDT"),
            ("America/Phoenix", "10:00 AM MST", "10:00 AM MST"),
            ("Europe/London", "5:00 PM GMT", "6:00 PM BST"),
            ("Europe/Berlin", "6:00 PM CET", "7:00 PM CEST"),
            ("Asia/Tokyo", "2:00 AM JST", "2:00 AM JST"),
            ("Asia/Dubai", "9:00 PM UTC+4", "9:00 PM UTC+4"),
            ("America/Sao_Paulo", "2:00 PM UTC-3", "2:00 PM UTC-3"),
            ("UTC", "5:00 PM UTC", "5:00 PM UTC"),
        )

        for zone, winter_text, summer_text in cases:
            with self.subTest(zone=zone):
                self.assertContains(
                    self.view_as(zone, self.detail_url(winter)),
                    winter_text,
                )
                self.assertContains(
                    self.view_as(zone, self.detail_url(summer)),
                    summer_text,
                )

    def test_visitors_and_unknown_zones_use_eastern(self):
        event = self.create_event(
            datetime(2099, 1, 15, 17, 0, tzinfo=dt_timezone.utc),
        )

        self.assertContains(
            self.client.get(self.detail_url(event)),
            "12:00 PM EST",
        )
        self.assertContains(
            self.view_as("Mars/Olympus", self.detail_url(event)),
            "12:00 PM EST",
        )

    def test_zone_does_not_leak_between_requests(self):
        self.view_as("Asia/Tokyo", reverse("events:event_list"))
        self.assertEqual(
            timezone.get_current_timezone_name(),
            "America/New_York",
        )

    def test_form_shows_the_entry_zone(self):
        self.client.force_login(self.organizer)
        response = self.client.get(reverse("events:event_create"))
        self.assertContains(
            response,
            "Times are in Pacific Time (Los Angeles)",
        )

    def test_calendar_uses_the_readers_date(self):
        event = self.create_event(
            datetime(2099, 1, 16, 2, 0, tzinfo=dt_timezone.utc),
        )
        params = {"view": "calendar", "year": 2099, "month": 1}

        for zone, expected in (
            ("America/Los_Angeles", date(2099, 1, 15)),
            ("Europe/Berlin", date(2099, 1, 16)),
        ):
            with self.subTest(zone=zone):
                response = self.view_as(
                    zone,
                    reverse("events:event_list"),
                    params,
                )
                days = [
                    day.date
                    for week in response.context["calendar_weeks"]
                    for day in week
                    if event in day.events
                ]
                self.assertEqual(days, [expected])

    def test_event_spanning_clock_change_labels_both_ends(self):
        # Clocks move forward at 2:00 AM on March 8, 2099.
        self.create_event(
            datetime(2099, 3, 8, 6, 0, tzinfo=dt_timezone.utc),
            hours=3,
        )
        response = self.view_as(
            "America/New_York",
            reverse("events:event_list"),
        )
        self.assertContains(response, "1:00 AM EST")
        self.assertContains(response, "5:00 AM EDT")

    def test_skipped_daylight_saving_time_is_rejected(self):
        response = self.post_event("2099-03-08T02:30", "2099-03-08T04:00")
        self.assertEqual(response.status_code, 200)
        self.assertIn("start_at", response.context["form"].errors)
        self.assertFalse(Event.objects.exists())


class SignOutTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.member = User.objects.create_user(
            username="sign_out_member",
            password="test-password",
            display_name="Sign Out Member",
            account_status=AccountStatus.MEMBER,
        )

    def setUp(self):
        self.client.force_login(self.member)
        self.form = f'action="{reverse("logout")}"'

    def test_app_shell_offers_menu_and_footer_sign_out(self):
        response = self.client.get(reverse("my_eldvatten"))

        self.assertContains(response, "Sign Out Member, account menu")
        self.assertContains(response, self.form, count=2)
        self.assertContains(response, "data-sign-out", count=2)
        self.assertContains(response, "js/accounts/account-menu.js")

    def test_settings_sign_out_uses_shared_handler(self):
        response = self.client.get(reverse("my_eldvatten") + "?section=settings")

        self.assertContains(response, "data-sign-out", count=3)

    def test_pending_account_can_reach_sign_out(self):
        User.objects.filter(pk=self.member.pk).update(
            account_status=AccountStatus.PENDING,
        )

        response = self.client.get(reverse("account_status"))

        self.assertContains(response, "data-sign-out", count=1)
        self.assertContains(response, "js/accounts/account-menu.js")

    def test_sign_out_ends_session(self):
        self.assertEqual(self.client.get(reverse("logout")).status_code, 405)

        response = self.client.post(reverse("logout"))

        self.assertRedirects(response, reverse("home"), fetch_redirect_response=False)
        self.assertNotIn("_auth_user_id", self.client.session)


class AccountAccessTests(TestCase):
    password = "Copper!41Meadow#Otter"
    restricted = (
        AccountStatus.PENDING,
        AccountStatus.SUSPENDED,
        AccountStatus.REJECTED,
    )

    @classmethod
    def setUpTestData(cls):
        cls.users = {
            status: User.objects.create_user(
                username=f"access_{status.lower()}",
                password=cls.password,
                account_status=status,
            )
            for status in AccountStatus
        }
        cls.member = cls.users[AccountStatus.MEMBER]
        cls.pending = cls.users[AccountStatus.PENDING]
        cls.suspended = cls.users[AccountStatus.SUSPENDED]
        cls.rejected = cls.users[AccountStatus.REJECTED]
        cls.disabled = cls.users[AccountStatus.DISABLED]

        cls.vote = Vote.objects.create(
            title="Access Test Vote",
            created_by=cls.member,
            requires_quorum=False,
            status=Vote.Status.OPEN,
            opened_at=timezone.now(),
        )
        for user in cls.users.values():
            VoteEligibleUser.objects.create(vote=cls.vote, user=user)

    def set_status(self, user, status):
        User.objects.filter(pk=user.pk).update(account_status=status)
        return User.objects.get(pk=user.pk)

    def grant(self, user, *codenames):
        user.user_permissions.add(
            *Permission.objects.filter(codename__in=codenames)
        )
        return User.objects.get(pk=user.pk)

    def make_event(self, organizer, visibility):
        start = timezone.now() + timedelta(days=1)
        return Event.objects.create(
            title="Access Test Event",
            start_at=start,
            end_at=start + timedelta(hours=2),
            organizer=organizer,
            visibility=visibility,
        )

    def app_routes(self, patterns=None, prefix="", namespace=""):
        if patterns is None:
            patterns = get_resolver().url_patterns

        for pattern in patterns:
            route = prefix + str(pattern.pattern)
            if isinstance(pattern, URLResolver):
                if pattern.namespace != "admin":
                    yield from self.app_routes(
                        pattern.url_patterns,
                        route,
                        f"{pattern.namespace}:" if pattern.namespace else "",
                    )
            else:
                url = "/" + re.sub(r"<[^>]+>", "1", route)
                yield namespace + pattern.name, url

    def notice(self, user, title, **fields):
        fields.setdefault("notification_type", Notification.Type.MESSAGE)
        return Notification.objects.create(user=user, title=title, **fields)

    def test_every_unlisted_route_is_closed_to_non_members(self):
        routes = dict(self.app_routes())
        listed = (
            RESTRICTED_ACCOUNT_ROUTES
            | LIMITED_ACCOUNT_ROUTES
            | PENDING_ACCOUNT_ROUTES
            | REJECTED_ACCOUNT_ROUTES
            | ACCOUNT_ENTRY_ROUTES
        )
        self.assertEqual(listed - routes.keys(), set())

        allowed = {
            AccountStatus.PENDING: LIMITED_ACCOUNT_ROUTES | PENDING_ACCOUNT_ROUTES,
            AccountStatus.SUSPENDED: LIMITED_ACCOUNT_ROUTES,
            AccountStatus.REJECTED: REJECTED_ACCOUNT_ROUTES,
        }
        all_permissions = list(Permission.objects.all())

        for status in self.restricted:
            user = self.users[status]
            user.is_staff = True
            user.save(update_fields=["is_staff"])
            user.user_permissions.set(all_permissions)
            self.client.force_login(user)

            for name, url in {**routes, "admin:index": "/admin/"}.items():
                if name in RESTRICTED_ACCOUNT_ROUTES or name in allowed[status]:
                    continue
                with self.subTest(status=status, route=name):
                    response = self.client.get(url)
                    if name in ACCOUNT_ENTRY_ROUTES:
                        self.assertRedirects(
                            response,
                            reverse("account_status"),
                            fetch_redirect_response=False,
                        )
                    else:
                        self.assertEqual(response.status_code, 403)

    def test_sign_in_lands_on_the_right_page(self):
        for status, landing in (
            (AccountStatus.MEMBER, "tavern_main"),
            (AccountStatus.PENDING, "account_status"),
            (AccountStatus.SUSPENDED, "account_status"),
            (AccountStatus.REJECTED, "account_status"),
        ):
            with self.subTest(status=status):
                self.client.logout()
                response = self.client.post(reverse("login"), {
                    "username": self.users[status].username,
                    "password": self.password,
                })
                self.assertRedirects(
                    response,
                    reverse("notifications:push_login_sync"),
                    fetch_redirect_response=False,
                )
                self.assertContains(
                    self.client.get(response.url),
                    f'data-redirect-url="{reverse(landing)}"',
                )

        self.client.force_login(self.rejected)
        self.assertContains(
            self.client.get(reverse("notifications:push_login_sync")),
            f'data-redirect-url="{reverse("account_status")}"',
        )
        self.assertRedirects(self.client.get(reverse("login")), reverse("account_status"))

        self.client.force_login(self.member)
        self.assertRedirects(
            self.client.get(reverse("account_status")),
            reverse("tavern_main"),
            fetch_redirect_response=False,
        )

    def test_disabled_account_cannot_sign_in(self):
        response = self.client.post(reverse("login"), {
            "username": self.disabled.username,
            "password": self.password,
        })
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_disabling_ends_an_open_session(self):
        self.client.force_login(self.member)
        self.set_status(self.member, AccountStatus.DISABLED)

        self.client.get(reverse("home"))
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_status_page_offers_only_allowed_tools(self):
        profile = f'action="{reverse("my_eldvatten_account_update")}"'
        password = f'action="{reverse("my_eldvatten_password_change")}"'
        reports = f'href="{reverse("feedback:my_reports")}"'

        for user, heading, tools in (
            (self.pending, "Approval Pending", {profile, password, reports}),
            (self.suspended, "Account Suspended", {password, reports}),
            (self.rejected, "Registration Not Approved", set()),
        ):
            with self.subTest(status=user.account_status):
                self.client.force_login(user)
                response = self.client.get(reverse("account_status"))
                self.assertContains(response, heading)
                self.assertContains(response, "Contact EldVatten")
                self.assertContains(response, "Notifications")
                for tool in (profile, password, reports):
                    check = self.assertContains if tool in tools else self.assertNotContains
                    check(response, tool)
                if user == self.rejected:
                    self.assertNotContains(response, "Enable Push on This Device")

                history = self.client.get(reverse("feedback:my_reports"))
                self.assertEqual(history.status_code, 200 if reports in tools else 403)

    def test_profile_and_password_changes_follow_status(self):
        self.client.force_login(self.pending)
        response = self.client.post(
            reverse("my_eldvatten_account_update"),
            {"display_name": "New Name"},
        )
        self.assertRedirects(response, reverse("account_status"))
        self.pending.refresh_from_db()
        self.assertEqual(self.pending.display_name, "New Name")

        data = {
            "old_password": self.password,
            "new_password1": "Violet!82Harbor#Falcon",
            "new_password2": "Violet!82Harbor#Falcon",
        }
        url = reverse("my_eldvatten_password_change")

        self.client.force_login(self.rejected)
        self.assertEqual(self.client.post(url, data).status_code, 403)

        self.client.force_login(self.suspended)
        self.assertEqual(
            self.client.post(
                reverse("my_eldvatten_account_update"),
                {"display_name": "Blocked"},
            ).status_code,
            403,
        )
        response = self.client.post(url, {**data, "old_password": "wrong"})
        self.assertEqual(
            response.url,
            reverse("account_status") + "?password=open#password",
        )
        self.assertTrue(self.client.get(response.url).context["password_open"])
        self.assertRedirects(self.client.post(url, data), reverse("account_status"))
        self.suspended.refresh_from_db()
        self.assertTrue(self.suspended.check_password(data["new_password1"]))

    def test_roles_pause_during_suspension_and_return_after(self):
        manager = self.grant(self.member, "approve_membership", "moderate_forum")
        self.assertTrue(manager.has_perm("accounts.approve_membership"))

        manager.account_status = AccountStatus.SUSPENDED
        manager.save(update_fields=["account_status"])

        self.assertFalse(manager.has_perm("accounts.approve_membership"))
        self.assertEqual(manager.get_user_permissions(), set())
        self.assertFalse(user_is_forum_moderator(manager))
        self.assertFalse(can_access_administration(manager))
        self.assertNotIn(manager, get_membership_approvers())
        self.assertEqual(manager.user_permissions.count(), 2)

        manager = self.set_status(manager, AccountStatus.MEMBER)
        self.assertTrue(manager.has_perm("accounts.approve_membership"))
        self.assertTrue(user_is_forum_moderator(manager))

    def test_superuser_is_exempt_from_status_limits(self):
        owner = User.objects.create_superuser(
            username="access_owner",
            email="owner@example.test",
            password=self.password,
        )
        self.assertEqual(owner.account_status, AccountStatus.PENDING)
        self.client.force_login(owner)
        self.assertEqual(self.client.get(reverse("administration:index")).status_code, 200)

        self.set_status(owner, AccountStatus.DISABLED)
        self.assertTrue(Client().login(username="access_owner", password=self.password))

    def test_votes_and_todo_require_membership(self):
        url = reverse("voting:vote_detail", args=[self.vote.pk])

        self.client.force_login(self.member)
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(len(get_todo_context(self.member)["todo_votes"]), 1)

        self.client.force_login(self.suspended)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(get_todo_context(self.suspended)["todo_votes"], [])
        self.assertEqual(get_needs_attention_items(self.suspended), [])

    def test_non_members_see_only_public_events(self):
        private = self.make_event(self.suspended, Event.Visibility.MEMBERS)
        public = self.make_event(self.member, Event.Visibility.PUBLIC)

        self.assertFalse(can_view_event(self.suspended, private))

        self.client.force_login(self.suspended)
        self.assertEqual(
            self.client.get(reverse("events:event_detail", args=[private.pk])).status_code,
            403,
        )
        self.assertTemplateUsed(
            self.client.get(reverse("events:event_detail", args=[public.pk])),
            "events/event_detail.html",
        )

    def test_new_notifications_follow_status(self):
        def recipients(**fields):
            return {
                item.user_id
                for item in create_notifications(
                    recipients=self.users.values(),
                    title="Notice",
                    **fields,
                )
            }

        limited = {self.member.pk, self.pending.pk, self.suspended.pk}
        notices = limited | {self.rejected.pk, self.disabled.pk}
        self.assertEqual(
            recipients(notification_type=Notification.Type.MESSAGE),
            {self.member.pk},
        )
        self.assertEqual(
            recipients(notification_type=Notification.Type.SYSTEM, source_type="User"),
            {self.member.pk},
        )
        self.assertEqual(
            recipients(notification_type=Notification.Type.ACCOUNT),
            notices,
        )
        self.assertEqual(
            recipients(notification_type=Notification.Type.SYSTEM, source_type="BugReport"),
            limited,
        )

    def test_old_notifications_are_hidden_until_restored(self):
        hidden = self.notice(self.suspended, "Private community notice")
        self.notice(
            self.suspended,
            "Your account notice",
            notification_type=Notification.Type.ACCOUNT,
        )
        self.client.force_login(self.suspended)

        response = self.client.get(reverse("account_status"))
        self.assertContains(response, "Your account notice")
        self.assertNotContains(response, "Private community notice")
        self.assertEqual(response.context["unread_count"], 1)

        for name in ("notification_open", "notification_mark_read"):
            response = self.client.post(
                reverse(f"notifications:{name}", args=[hidden.pk])
            )
            self.assertEqual(response.status_code, 404)

        self.client.post(reverse("notifications:notification_mark_all_read"))
        hidden.refresh_from_db()
        self.assertFalse(hidden.is_read)

        self.set_status(self.suspended, AccountStatus.MEMBER)
        self.assertContains(
            self.client.get(reverse("my_eldvatten") + "?section=notifications"),
            "Private community notice",
        )


class MembershipStatusNotificationTests(AccountManagementTestBase):
    def setUp(self):
        super().setUp()
        self.pending.refresh_from_db()
        self.member.refresh_from_db()

    def notices(self, account):
        return Notification.objects.filter(
            user=account,
            notification_type=Notification.Type.ACCOUNT,
            source_type="AccountStatus",
        )

    def change(self, account, status, actor=None):
        return self.change_status(
            actor=actor or self.manager,
            account=account,
            status=status,
        )

    def test_each_status_change_notifies_the_account(self):
        cases = (
            (self.pending, AccountStatus.PENDING, AccountStatus.MEMBER, self.approver, "Membership approved", "tavern_main"),
            (self.pending, AccountStatus.PENDING, AccountStatus.REJECTED, self.approver, "Registration not approved", "account_status"),
            (self.pending, AccountStatus.PENDING, AccountStatus.DISABLED, self.manager, "Account disabled", None),
            (self.member, AccountStatus.MEMBER, AccountStatus.SUSPENDED, self.manager, "Account suspended", "account_status"),
            (self.member, AccountStatus.MEMBER, AccountStatus.DISABLED, self.manager, "Account disabled", None),
            (self.member, AccountStatus.SUSPENDED, AccountStatus.MEMBER, self.manager, "Membership restored", "tavern_main"),
            (self.member, AccountStatus.SUSPENDED, AccountStatus.DISABLED, self.manager, "Account disabled", None),
            (self.pending, AccountStatus.REJECTED, AccountStatus.PENDING, self.manager, "Registration reopened", "account_status"),
            (self.member, AccountStatus.DISABLED, AccountStatus.PENDING, self.manager, "Registration reopened", "account_status"),
        )

        for account, start, status, actor, title, destination in cases:
            with self.subTest(start=start, status=status):
                account.account_status = start
                account.save(update_fields=["account_status"])
                self.notices(account).delete()

                self.change(account, status, actor=actor)
                notice = self.notices(account).get()

                self.assertEqual(notice.title, title)
                self.assertEqual(
                    notice.target_url,
                    reverse(destination) if destination else "",
                )

    def test_unchanged_status_creates_no_notice(self):
        self.change(self.member, AccountStatus.MEMBER)
        self.assertFalse(self.notices(self.member).exists())

    def test_failed_status_change_creates_no_notice(self):
        with self.assertRaises(PermissionDenied):
            self.change(self.pending, AccountStatus.DISABLED, actor=self.approver)

        self.assertFalse(self.notices(self.pending).exists())

    def test_limited_accounts_can_read_their_notice(self):
        cases = (
            (self.pending, AccountStatus.REJECTED, self.approver, "Registration not approved"),
            (self.member, AccountStatus.SUSPENDED, self.manager, "Account suspended"),
        )

        for account, status, actor, title in cases:
            with self.subTest(status=status):
                self.change(account, status, actor=actor)
                notice = self.notices(account).get()
                self.client.force_login(account)

                response = self.client.get(reverse("account_status"))
                self.assertContains(response, title)

                opened = self.client.get(
                    reverse("notifications:notification_open", args=[notice.pk])
                )
                self.assertRedirects(
                    opened,
                    reverse("account_status"),
                    fetch_redirect_response=False,
                )
                notice.refresh_from_db()
                self.assertTrue(notice.is_read)
                self.client.logout()

        self.client.force_login(self.pending)
        self.assertNotContains(
            self.client.get(reverse("account_status")),
            "Change Password",
        )
        self.assertEqual(
            self.client.get(reverse("feedback:my_reports")).status_code,
            403,
        )

    def test_pending_account_can_read_a_reopen_notice(self):
        self.pending.account_status = AccountStatus.REJECTED
        self.pending.save(update_fields=["account_status"])
        self.change(self.pending, AccountStatus.PENDING)
        self.client.force_login(self.pending)
        self.assertContains(
            self.client.get(reverse("account_status")),
            "Registration reopened",
        )

    def test_approved_account_can_read_its_notice(self):
        self.change(self.pending, AccountStatus.MEMBER, actor=self.approver)
        self.client.force_login(self.pending)
        self.assertContains(
            self.client.get(reverse("my_eldvatten") + "?section=notifications"),
            "Membership approved",
        )

    def test_django_admin_status_change_notifies_the_account(self):
        from django.contrib.admin.sites import AdminSite
        from accounts.admin import CustomUserAdmin

        request = self.make_request(self.administrator)
        self.member.account_status = AccountStatus.SUSPENDED
        CustomUserAdmin(User, AdminSite()).save_model(
            request,
            self.member,
            form=None,
            change=True,
        )

        notice = self.notices(self.member).get()
        self.assertEqual(notice.title, "Account suspended")

        self.member.display_name = "Still Suspended"
        CustomUserAdmin(User, AdminSite()).save_model(
            request,
            self.member,
            form=None,
            change=True,
        )
        self.assertEqual(self.notices(self.member).count(), 1)
