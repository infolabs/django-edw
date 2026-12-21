from django.apps import AppConfig


class EdwAiAppConfig(AppConfig):
    name = "edw_ai_app"
    label = "edw_ai_test"
    default_auto_field = "django.db.models.AutoField"

    def ready(self):
        from edw.models.data_mart import DataMartModel
        from edw.models.entity import EntityModel

        EntityModel._entities_types_cache = {}
        DataMartModel._permissions_for_Clean_Check = True
