from django.apps import AppConfig


class EdwAttachmentsAppConfig(AppConfig):
    name = 'edw_attachments_app'
    label = 'edw_attachments'
    default_auto_field = 'django.db.models.AutoField'

    def ready(self):
        from edw.models.data_mart import DataMartModel
        from edw.models.entity import EntityModel

        EntityModel._entities_types_cache = {}
        DataMartModel._permissions_for_Clean_Check = True
