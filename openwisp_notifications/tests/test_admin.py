import copy
import uuid
from unittest.mock import patch

from django.contrib import admin as django_admin
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.contrib.admin.sites import AdminSite
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.forms.widgets import MediaOrderConflictWarning
from django.test import TestCase, override_settings, tag
from django.urls import reverse

from openwisp_notifications import settings as app_settings
from openwisp_notifications.admin import OrganizationNotificationSettingsInline
from openwisp_notifications.signals import notify
from openwisp_notifications.swapper import load_model, swapper_load_model
from openwisp_notifications.templatetags.notification_tags import (
    has_notification_setting_permission,
)
from openwisp_notifications.types import NOTIFICATION_TYPES
from openwisp_notifications.widgets import _add_object_notification_widget
from openwisp_users.admin import OrganizationAdmin, UserAdmin
from openwisp_users.tests.utils import TestMultitenantAdminMixin

from .test_helpers import MessagingRequest, get_notification_setting_permission

Notification = load_model("Notification")
NotificationSetting = load_model("NotificationSetting")
notification_queryset = Notification.objects.order_by("-timestamp")
Group = swapper_load_model("openwisp_users", "Group")
OrganizationUser = swapper_load_model("openwisp_users", "OrganizationUser")
Organization = swapper_load_model("openwisp_users", "Organization")


class MockUser:
    def __init__(self, is_superuser=False):
        self.is_superuser = is_superuser
        self.id = uuid.uuid4()

    def has_perm(self, perm):
        return True

    @property
    def pk(self):
        return self.id


User = get_user_model()
su_request = MessagingRequest()
su_request.user = MockUser(is_superuser=True)

op_request = MessagingRequest()
op_request.user = MockUser(is_superuser=False)


class BaseTestAdmin(TestMultitenantAdminMixin, TestCase):
    def _login_admin(self):
        u = User.objects.create_superuser("admin", "admin", "test@test.com")
        self.client.force_login(u)
        return u

    def setUp(self):
        self.admin = self._login_admin()
        self.notification_options = dict(
            sender=self.admin,
            recipient=self.admin,
            description="Test Notification",
            verb="Test Notification",
            email_subject="Test Email subject",
            type="generic_message",
            url="localhost:8000/admin",
        )
        self.site = AdminSite()

    @property
    def _url(self):
        return reverse("admin:index")

    def _expected_output(self, count=None):
        if count:
            return '<span id="ow-notification-count">{0}</span>'.format(count)
        return 'id="openwisp_notifications">'


class TestAdmin(BaseTestAdmin):
    """
    Tests notifications in admin
    """

    app_label = "openwisp_notifications"
    users_app_label = "openwisp_users"

    def test_zero_notifications(self):
        r = self.client.get(self._url)
        self.assertContains(r, self._expected_output())

    def test_non_zero_notifications(self):
        patched_function = "openwisp_notifications.templatetags.notification_tags._get_user_unread_count"
        with self.subTest("Test UI for less than 100 notifications"):
            with patch(patched_function, return_value=10):
                r = self.client.get(self._url)
                self.assertContains(r, self._expected_output("10"))

        Notification.invalidate_unread_cache(self.admin)

        with self.subTest("Test UI for 99+ notifications"):
            with patch(patched_function, return_value=100):
                r = self.client.get(self._url)
                self.assertContains(r, self._expected_output("99+"))

    def test_cached_value(self):
        self.client.get(self._url)
        cache_key = Notification.count_cache_key(self.admin.pk)
        self.assertEqual(cache.get(cache_key), 0)
        return cache_key

    @patch.dict(
        NOTIFICATION_TYPES,
        {"generic_message": NOTIFICATION_TYPES["generic_message"]},
        clear=True,
    )
    def test_cached_invalidation(self):
        cache_key = self.test_cached_value()
        notify.send(**self.notification_options)
        self.assertIsNone(cache.get(cache_key))
        self.client.get(self._url)
        self.assertEqual(cache.get(cache_key), 1)

    @tag("skip_prod")
    # This tests depends on the static storage backend of the project.
    # In prod environment, the filenames could get changed due to
    # static minification and cache invalidation. Hence, these tests
    # should not be run on prod environment because they'll fail.
    def test_default_notification_setting(self):
        res = self.client.get(self._url)
        self.assertContains(
            res, "/static/openwisp-notifications/audio/notification_bell.mp3"
        )
        self.assertContains(res, "window.location")

    @tag("skip_prod")
    # For more info, look at TestAdmin.test_default_notification_setting
    @patch.object(
        app_settings,
        "SOUND",
        "/static/notification.mp3",
    )
    def test_notification_sound_setting(self):
        res = self.client.get(self._url)
        self.assertContains(res, "/static/notification.mp3")
        self.assertNotContains(
            res, "/static/openwisp-notifications/audio/notification_bell.mp3"
        )

    @patch.object(
        app_settings,
        "HOST",
        "https://example.com",
    )
    def test_notification_host_setting(self):
        res = self.client.get(self._url)
        self.assertContains(res, "https://example.com")
        self.assertNotContains(res, "window.location")

    def test_login_load_javascript(self):
        self.client.logout()
        response = self.client.get(reverse("admin:login"))
        self.assertNotContains(response, "notifications.js")

    def test_websocket_protocol(self):
        with self.subTest("Test in production environment"):
            response = self.client.get(self._url)
            self.assertContains(response, "wss")

    def test_ignore_notification_widget_add_view(self):
        url = reverse(f"admin:{self.users_app_label}_organization_add")
        response = self.client.get(url)
        self.assertNotContains(response, "owIsChangeForm")

    def test_notification_preferences_button_staff_user(self):
        user = self._create_user(
            username="btn_tester", email="btn_tester@test.com", is_staff=True
        )
        user_admin_page = reverse(
            f"admin:{self.users_app_label}_user_change", args=(user.pk,)
        )
        expected_url = reverse(
            "notifications:user_notification_preference", args=(user.pk,)
        )
        expected_html = (
            f'<a class="button" href="{expected_url}">Notification Preferences</a>'
        )

        # Button appears for staff user
        with self.subTest("Button should appear for staff user"):
            response = self.client.get(user_admin_page)
            self.assertContains(response, expected_html, html=True)

        with self.subTest("Superuser does not see button for non-staff user"):
            user.is_staff = False
            user.full_clean()
            user.save()
            response = self.client.get(user_admin_page)
            self.assertNotContains(response, expected_html, html=True)

    def test_notification_preferences_button_with_permission(self):
        perm = get_notification_setting_permission("change")
        org = self._get_org()
        staff_perm = self._create_administrator(
            username="perm_viewer",
            email="perm_viewer@test.com",
            organizations=[org],
        )
        staff_perm.user_permissions.add(perm)
        target_staff = self._create_user(
            username="staff_target_with_perm",
            email="staff_target_with_perm@test.com",
            is_staff=True,
        )
        OrganizationUser.objects.create(
            user=target_staff, organization=org, is_admin=False
        )
        target_staff_page = reverse(
            f"admin:{self.users_app_label}_user_change", args=(target_staff.pk,)
        )
        expected_url = reverse(
            "notifications:user_notification_preference", args=(target_staff.pk,)
        )
        expected_html = (
            f'<a class="button" href="{expected_url}">Notification Preferences</a>'
        )
        self.client.force_login(staff_perm)
        response = self.client.get(target_staff_page)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, expected_html, html=True)

        non_staff = self._create_user(
            username="non_staff_target",
            email="non_staff_target@test.com",
            is_staff=False,
        )
        OrganizationUser.objects.create(
            user=non_staff, organization=org, is_admin=False
        )
        non_staff_page = reverse(
            f"admin:{self.users_app_label}_user_change", args=(non_staff.pk,)
        )
        expected_url = reverse(
            "notifications:user_notification_preference", args=(non_staff.pk,)
        )
        expected_html = (
            f'<a class="button" href="{expected_url}">Notification Preferences</a>'
        )
        response = self.client.get(non_staff_page)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, expected_html, html=True)

    def test_notification_preferences_button_without_permission(self):
        org = self._get_org()
        staff_noperm = self._create_administrator(
            username="no_perm_viewer",
            email="no_perm_viewer@test.com",
            organizations=[org],
        )
        perm = get_notification_setting_permission("change")
        staff_noperm.user_permissions.remove(perm)
        for group in staff_noperm.groups.all():
            group.permissions.remove(perm)
        target_staff = self._create_user(
            username="staff_target",
            email="staff_target@test.com",
            is_staff=True,
        )
        OrganizationUser.objects.create(
            user=target_staff, organization=org, is_admin=False
        )
        target_staff_page = reverse(
            f"admin:{self.users_app_label}_user_change", args=(target_staff.pk,)
        )
        expected_url = reverse(
            "notifications:user_notification_preference", args=(target_staff.pk,)
        )
        expected_html = (
            f'<a class="button" href="{expected_url}">Notification Preferences</a>'
        )
        self.client.force_login(staff_noperm)
        response = self.client.get(target_staff_page)
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, expected_html, html=True)

    def test_notification_preferences_button_outside_managed_org(self):
        org_b = self._create_org(name="other org", slug="other-org")
        perm = get_notification_setting_permission("change")
        requester = self._create_administrator(
            username="requester",
            email="requester@test.com",
            organizations=[self._get_org()],
        )
        requester.user_permissions.add(perm)
        target_outside = self._create_user(
            username="outside_target",
            email="outside_target@test.com",
            is_staff=True,
        )
        OrganizationUser.objects.create(
            user=target_outside, organization=org_b, is_admin=False
        )

        with self.subTest("Tag returns False for target outside managed orgs"):
            self.assertFalse(
                has_notification_setting_permission(requester, target_outside)
            )

        with self.subTest("Tag returns True without target user"):
            self.assertTrue(has_notification_setting_permission(requester))

    def test_user_delete_detaches_notifications(self):
        """Check that the admin does not delete thousands of notifications in the request.

        Regression test for https://github.com/openwisp/openwisp-notifications/issues/537.
        """
        for user_count in (1, 2):
            with self.subTest(user_count=user_count):
                users = [
                    self._create_user(
                        username=f"user-{user_count}-{i}",
                        email=f"user-{user_count}-{i}@test.com",
                    )
                    for i in range(user_count)
                ]
                user_ids = [user.pk for user in users]
                notifications = Notification.objects.bulk_create(
                    [
                        Notification(
                            actor=self.admin,
                            recipient=user,
                            type="generic_message",
                            verb="Test",
                        )
                        for user in users
                        for _ in range(4001)
                    ]
                )
                if user_count == 1:
                    url = reverse(
                        f"admin:{self.users_app_label}_user_delete", args=user_ids
                    )
                    confirmation = self.client.get(url)
                    post_data = {}
                else:
                    url = reverse(f"admin:{self.users_app_label}_user_changelist")
                    post_data = {
                        "action": "delete_selected_overridden",
                        ACTION_CHECKBOX_NAME: user_ids,
                    }
                    confirmation = self.client.post(url, post_data)
                self.assertEqual(confirmation.status_code, 200)
                self.assertNotIn(
                    str(Notification._meta.verbose_name_plural),
                    dict(confirmation.context["model_count"]),
                )
                response = self.client.post(url, {**post_data, "post": "yes"})
                self.assertEqual(response.status_code, 302)
                self.assertFalse(User.objects.filter(pk__in=user_ids).exists())
                self.assertEqual(
                    Notification.objects.filter(
                        pk__in=[notification.pk for notification in notifications],
                        recipient__isnull=True,
                    ).count(),
                    len(notifications),
                )


class TestOrganizationNotificationsSettingsAdmin(BaseTestAdmin):
    app_label = "openwisp_notifications"
    users_app_label = "openwisp_users"

    def test_organization_notifications_settings_admin(self):
        org = self._get_org()
        path = reverse(
            f"admin:{self.users_app_label}_organization_change", args=(org.pk,)
        )
        response = self.client.get(path)
        self.assertContains(response, "Notification Settings")
        self.assertContains(
            response,
            "<h3><b>Notification Settings:</b>"
            '<span class="inline_label">'
            f"OrganizationNotificationSettings object ({org.notification_settings.pk})"
            "</span></h3>",
            html=True,
        )
        self.assertNotContains(
            response,
            '<a href="#">Add another Notification Settings</a>',
            html=True,
        )

    def test_permissions(self):
        org = self._get_org()
        org_settings = org.notification_settings
        org_settings.web = True
        org_settings.email = True
        org_settings.full_clean()
        org_settings.save()
        path = reverse(
            f"admin:{self.users_app_label}_organization_change", args=(org.pk,)
        )
        response = self.client.get(path)
        with self.subTest("Operator has read only permissions"):
            operator = self._create_operator(organizations=[org])
            self.client.force_login(operator)
            response = self.client.get(path)
            self.assertContains(response, "Notification Settings")
            self.assertNotContains(
                response,
                '<select name="notification_settings-0-web"',
            )
            self.assertNotContains(
                response,
                '<select name="notification_settings-0-email"',
            )
            self.assertContains(
                response, "<label>Web notifications enabled:</label>", html=True
            )
            self.assertContains(
                response, "<label>Email notifications enabled:</label>", html=True
            )
            inline_admin_form = next(
                form
                for inline in response.context["inline_admin_formsets"]
                if inline.formset.prefix == "notification_settings"
                for form in inline
            )
            readonly_fields = {
                field.field["name"]: field.contents()
                for fieldset in inline_admin_form
                for line in fieldset
                for field in line
                if field.is_readonly
            }
            icon = '<img src="/static/admin/img/icon-yes.svg" alt="True">'
            self.assertEqual(readonly_fields.get("web"), icon)
            self.assertEqual(readonly_fields.get("email"), icon)

        with self.subTest("Administrator has change permissions"):
            admin = self._create_administrator(organizations=[org])
            self.client.force_login(admin)
            response = self.client.get(path)
            self.assertContains(response, "Notification Settings")
            self.assertContains(
                response,
                '<select name="notification_settings-0-web"',
            )
            self.assertContains(
                response,
                '<select name="notification_settings-0-email"',
            )

    def test_disabled_organization_inline_readonly(self):
        def notification_settings_payload(organization):
            return {
                "owner-TOTAL_FORMS": "0",
                "owner-INITIAL_FORMS": "0",
                "notification_settings-TOTAL_FORMS": "1",
                "notification_settings-INITIAL_FORMS": "1",
                "notification_settings-0-organization": str(organization.pk),
                "notification_settings-0-web": "False",
                "notification_settings-0-email": "False",
            }

        org_admin = OrganizationAdmin(Organization, django_admin.site)
        active_org = self._get_org()
        disabled_org = self._create_org(name="disabled-org", is_active=False)
        self._test_disabled_org_admin_inline_readonly(
            org_admin,
            disabled_org,
            active_obj=active_org,
            inline_models=(OrganizationNotificationSettingsInline,),
        )

        with self.subTest("Disabled organization settings cannot be changed"):
            org_settings = disabled_org.notification_settings
            org_settings.web = True
            org_settings.email = True
            org_settings.save()
            path = reverse(
                f"admin:{self.users_app_label}_organization_change",
                args=(disabled_org.pk,),
            )
            response = self.client.post(
                path, notification_settings_payload(disabled_org)
            )
            self.assertEqual(response.status_code, 302)
            org_settings.refresh_from_db()
            self.assertEqual(org_settings.web, True)
            self.assertEqual(org_settings.email, True)
            disabled_org.refresh_from_db()
            self.assertEqual(disabled_org.is_active, False)

        with self.subTest("Active organization settings can be changed"):
            org_settings = active_org.notification_settings
            org_settings.web = True
            org_settings.email = True
            org_settings.save()
            path = reverse(
                f"admin:{self.users_app_label}_organization_change",
                args=(active_org.pk,),
            )
            payload = notification_settings_payload(active_org)
            payload.update(
                {
                    "name": active_org.name,
                    "slug": active_org.slug,
                    "is_active": "on",
                }
            )
            response = self.client.post(path, payload)
            self.assertEqual(response.status_code, 302)
            org_settings.refresh_from_db()
            self.assertEqual(org_settings.web, False)
            self.assertEqual(org_settings.email, False)


@tag("skip_prod")
# For more info, look at TestAdmin.test_default_notification_setting
class TestAdminMedia(BaseTestAdmin):
    """
    Tests notifications admin media
    """

    users_app_label = "openwisp_users"

    def test_jquery_import(self):
        response = self.client.get(self._url)
        self.assertInHTML(
            '<script src="/static/admin/js/jquery.init.js">',
            str(response.content),
            1,
        )
        self.assertInHTML(
            '<script src="/static/admin/js/vendor/jquery/jquery.min.js">',
            str(response.content),
            1,
        )

        response = self.client.get(reverse("admin:sites_site_changelist"))
        self.assertIn(
            "/static/admin/js/jquery.init.js",
            str(response.content),
            1,
        )
        self.assertIn(
            "/static/admin/js/vendor/jquery/jquery.min.js",
            str(response.content),
            1,
        )

    def test_object_notification_setting_empty(self):
        response = self.client.get(
            reverse(f"admin:{self.users_app_label}_user_change", args=(self.admin.pk,))
        )
        self.assertNotContains(
            response, 'src="/static/openwisp-notifications/js/object-notifications.js"'
        )

    @override_settings(
        OPENWISP_NOTIFICATIONS_IGNORE_ENABLED_ADMIN=["openwisp_users.admin.UserAdmin"],
    )
    def test_object_notification_setting_configured(self):
        original_media = getattr(UserAdmin, "Media", None)
        if original_media is not None:
            original_js = copy.deepcopy(getattr(original_media, "js", None))
            original_css = copy.deepcopy(getattr(original_media, "css", None))
        else:
            original_js = original_css = None
        try:
            _add_object_notification_widget()
            response = self.client.get(
                reverse(
                    f"admin:{self.users_app_label}_user_change", args=(self.admin.pk,)
                )
            )
            self.assertContains(
                response,
                'src="/static/openwisp-notifications/js/object-notifications.js"',
                1,
            )
            with self.assertWarns(MediaOrderConflictWarning):
                _add_object_notification_widget()
                response = self.client.get(
                    reverse(
                        f"admin:{self.users_app_label}_user_change",
                        args=(self.admin.pk,),
                    )
                )
                self.assertContains(
                    response,
                    'src="/static/openwisp-notifications/js/object-notifications.js"',
                )
            UserAdmin.Media.css = {"all": list()}
            UserAdmin.Media.js = list()
            _add_object_notification_widget()
            self.client.get(
                reverse(
                    f"admin:{self.users_app_label}_user_change", args=(self.admin.pk,)
                )
            )
            UserAdmin.Media.js = []
            UserAdmin.Media.css = {}
            _add_object_notification_widget()
            self.client.get(
                reverse(
                    f"admin:{self.users_app_label}_user_change", args=(self.admin.pk,)
                )
            )
        finally:
            if original_media is not None:
                UserAdmin.Media = original_media
                if original_js is not None:
                    UserAdmin.Media.js = original_js
                elif hasattr(UserAdmin.Media, "js"):
                    delattr(UserAdmin.Media, "js")
                if original_css is not None:
                    UserAdmin.Media.css = original_css
                elif hasattr(UserAdmin.Media, "css"):
                    delattr(UserAdmin.Media, "css")
            elif hasattr(UserAdmin, "Media"):
                delattr(UserAdmin, "Media")
