from django.apps import AppConfig


class LegislationConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.legislation"
    label = "legislation"
    verbose_name = "Legislation"

    def ready(self):
        from django.db.models.signals import pre_delete

        from .models import Bill
        from .similarity import invalidate_deleted_target

        pre_delete.connect(
            invalidate_deleted_target,
            sender=Bill,
            dispatch_uid="ranked_bill_target_deleted",
        )
