import logging
from datetime import timedelta

from celery import shared_task
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ObjectDoesNotExist
from django.db import router
from django.db.models import Q
from django.db.utils import OperationalError
from django.utils import timezone

from openwisp_notifications import settings as app_settings
from openwisp_notifications import types
from openwisp_notifications.swapper import load_model, swapper_load_model
from openwisp_notifications.utils import send_notification_email
from openwisp_utils.tasks import OpenwispCeleryTask

logger = logging.getLogger(__name__)

User = get_user_model()

Notification = load_model("Notification")
NotificationSetting = load_model("NotificationSetting")
IgnoreObjectNotification = load_model("IgnoreObjectNotification")

Organization = swapper_load_model("openwisp_users", "Organization")
OrganizationUser = swapper_load_model("openwisp_users", "OrganizationUser")


@shared_task(base=OpenwispCeleryTask)
def delete_obsolete_objects(instance_app_label, instance_model, instance_id):
    """
    Delete Notification and IgnoreObjectNotification objects having
    instance' as related objects..
    """
    try:
        instance_content_type = ContentType.objects.get_by_natural_key(
            instance_app_label, instance_model
        )
    except ContentType.DoesNotExist:
        return
    else:
        # Delete Notification objects
        where = (
            Q(actor_content_type=instance_content_type)
            | Q(action_object_content_type=instance_content_type)
            | Q(target_content_type=instance_content_type)
        )
        where = where & (
            Q(actor_object_id=instance_id)
            | Q(action_object_object_id=instance_id)
            | Q(target_object_id=instance_id)
        )
        Notification.objects.filter(where).delete()

        # Delete IgnoreObjectNotification objects
        try:
            IgnoreObjectNotification.objects.filter(
                object_id=instance_id, object_content_type_id=instance_content_type.pk
            ).delete()
        except OperationalError:
            # Raised when an object is deleted in migration
            return


@shared_task(base=OpenwispCeleryTask)
def delete_notification(notification_id):
    Notification.objects.filter(pk=notification_id).delete()


@shared_task
def delete_old_notifications(days, using=None):
    """Delete old and detached notifications on the scheduled or routed database."""
    using = using or router.db_for_write(Notification)
    delete_detached_notifications(using)
    Notification.objects.using(using).filter(
        timestamp__lte=timezone.now() - timedelta(days=days)
    ).delete()


def _resolve_initial_notification_setting(global_value, org_value):
    """
    Resolve initial stored value for a notification preference.

    Stored semantics:

    - False: explicit override disabling notifications
    - None: inherit effective value from org/type defaults

    We never persist True because enabled/default states are
    represented through inheritance.
    """
    if global_value is False:
        return False
    if org_value is False:
        return False
    return None


# Following tasks updates notification settings in database.
# 'ns' is short for notification_setting
def create_notification_settings(user, organizations, notification_types):
    global_setting, _ = NotificationSetting.objects.get_or_create(
        user=user, organization=None, type=None, defaults={"email": True, "web": True}
    )
    if global_setting.deleted:
        global_setting.deleted = False
        global_setting.save(update_fields=["deleted"])

    for type in notification_types:
        for org in organizations:
            # Any new notification setting shall inherit user's global
            # notification preferences.
            try:
                org_notification_settings = org.notification_settings
                org_email = org_notification_settings.email
                org_web = org_notification_settings.web
            except ObjectDoesNotExist:
                org_email = app_settings.EMAIL_ENABLED
                org_web = app_settings.WEB_ENABLED

            email = _resolve_initial_notification_setting(
                global_setting.email,
                org_email,
            )
            web = _resolve_initial_notification_setting(
                global_setting.web,
                org_web,
            )
            # If NotificationSetting already exists, then we ensure it is not marked deleted
            updated = NotificationSetting.objects.filter(
                user=user, type=type, organization=org
            ).update(deleted=False)
            if not updated:
                # "updated" will be 0 if no NotificationSetting was found.
                # In this case, we create a new NotificationSetting.
                NotificationSetting.objects.create(
                    user=user,
                    type=type,
                    organization=org,
                    email=email,
                    web=web,
                    deleted=False,
                )


@shared_task(base=OpenwispCeleryTask)
def create_superuser_notification_settings(user_id):
    """
    Adds notification settings for privileged users.
    Creates a global row for staff and a full association grid for superusers.
    This works on either staff users or super users.
    """
    user = User.objects.get(pk=user_id)
    if user.is_superuser:
        create_notification_settings(
            user=user,
            organizations=Organization.objects.all(),
            notification_types=types.NOTIFICATION_TYPES.keys(),
        )
    elif user.is_staff:
        # Empty iterables create only the global setting row.
        create_notification_settings(user=user, organizations=[], notification_types=[])


@shared_task(base=OpenwispCeleryTask)
def superuser_demoted_notification_setting(user_id):
    """
    Flags NotificationSettings as deleted for non-managed organizations
    when a superuser is demoted to a non-superuser, or privileges are removed.
    """
    user = User.objects.get(pk=user_id)
    qs = NotificationSetting.objects.filter(user_id=user_id).exclude(
        organization__in=user.organizations_managed
    )
    # Do not delete global setting if user is staff or manages at least one organization
    if user.is_staff or user.organizations_managed:
        qs = qs.exclude(organization=None)
    qs.update(deleted=True)


@shared_task(base=OpenwispCeleryTask)
def ns_register_unregister_notification_type(
    notification_type=None, delete_unregistered=True
):
    """
    Creates notification setting for registered notification types.
    Deletes notification for unregistered notification types.
    """

    notification_types = (
        [notification_type] if notification_type else types.NOTIFICATION_TYPES.keys()
    )

    organizations = Organization.objects.all()
    # Create notification settings for superusers
    for user in User.objects.filter(is_superuser=True).iterator():
        create_notification_settings(user, organizations, notification_types)

    # Create notification settings for staff users
    # Skip during single-type registration since global rows are independent of types
    if notification_type is None:
        for user in User.objects.filter(is_staff=True, is_superuser=False).iterator():
            create_notification_settings(user, [], [])

    # Create notification settings for organization admin
    for org_user in OrganizationUser.objects.select_related(
        "user", "organization"
    ).filter(is_admin=True, user__is_superuser=False):
        create_notification_settings(
            org_user.user, [org_user.organization], notification_types
        )

    if delete_unregistered:
        # Delete all notification settings for unregistered notification types
        # exclude(type=None) protects the global settings row from deletion
        NotificationSetting.objects.exclude(type__in=notification_types).exclude(
            type=None
        ).update(deleted=True)
        # Delete notifications related to unregister notification types
        Notification.objects.exclude(type__in=notification_types).delete()


@shared_task(base=OpenwispCeleryTask)
def update_org_user_notificationsetting(org_user_id, user_id, org_id, is_org_admin):
    """
    Adds notification settings for all notification types when a new
    organization user is added.
    """
    user = User.objects.get(pk=user_id)
    if not user.is_superuser:
        # The following query covers conditions for change in admin status
        # and organization field of related OrganizationUser objects
        qs = NotificationSetting.objects.filter(user=user).exclude(
            organization_id__in=user.organizations_managed
        )
        # Do not delete global setting if user is staff or manages at least one organization
        if user.is_staff or user.organizations_managed:
            qs = qs.exclude(organization=None)
        qs.update(deleted=True)

    if not is_org_admin:
        return

    # Create new notification settings
    organization = Organization.objects.get(id=org_id)
    create_notification_settings(
        user=user,
        organizations=[organization],
        notification_types=types.NOTIFICATION_TYPES.keys(),
    )


@shared_task(base=OpenwispCeleryTask)
def ns_organization_user_deleted(user_id, org_id):
    """
    Deletes notification settings for all notification types when
    an organization user is deleted.
    """
    NotificationSetting.objects.filter(user_id=user_id, organization_id=org_id).update(
        deleted=True
    )


@shared_task(base=OpenwispCeleryTask)
def ns_organization_created(instance_id):
    """
    Adds notification setting of all registered types
    for a newly created organization.
    """
    organization = Organization.objects.get(id=instance_id)
    for user in User.objects.filter(is_superuser=True):
        create_notification_settings(
            user=user,
            organizations=[organization],
            notification_types=types.NOTIFICATION_TYPES.keys(),
        )


@shared_task(base=OpenwispCeleryTask)
def delete_ignore_object_notification(instance_id):
    """
    Deletes IgnoreObjectNotification object post it's expiration.
    """
    IgnoreObjectNotification.objects.filter(id=instance_id).delete()


@shared_task(base=OpenwispCeleryTask)
def send_batched_email_notifications(user_id):
    """
    Sends a summary of notifications to the specified email address.
    """
    __, batch_start_time, batched_notifications = (
        Notification.get_user_batch_email_data(user_id, pop=True)
    )

    if not batched_notifications:
        return

    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        logger.error(
            "Failed to send batched email notifications:"
            f" User with ID {user_id} not found in the database."
        )
        return

    unsent_notifications_query = Notification.objects.filter(
        recipient=user, unread=True, id__in=batched_notifications
    ).order_by("-timestamp")
    notifications_count = unsent_notifications_query.count()
    if notifications_count == 0:
        # The user have already read all the notifications.
        # Don't send batch summary.
        return

    send_notification_email(
        unsent_notifications_query,
        since=batch_start_time,
        notifications_count=notifications_count,
        user=user,
    )

    unsent_notifications_query.update(emailed=True)
    Notification.set_last_email_sent_time_for_user(user)


@shared_task
def delete_detached_notifications(using=None):
    """Remove notifications detached by committed user deletions."""
    using = using or router.db_for_write(Notification)
    detached = Notification.objects.using(using).filter(recipient__isnull=True)
    batch_size = 500
    # Budget for the initial backlog so new detachments cannot prolong this run.
    for _batch in range(0, detached.count(), batch_size):
        pks = list(detached.order_by("pk").values_list("pk", flat=True)[:batch_size])
        if not pks:
            return
        detached.filter(pk__in=pks).delete()
