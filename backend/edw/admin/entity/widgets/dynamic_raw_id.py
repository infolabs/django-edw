from django.contrib.admin.views.main import TO_FIELD_VAR
from dynamic_raw_id.widgets import DynamicRawIDWidget


#==============================================================================
# ModelRel
#==============================================================================
class Field:
    def __init__(self, name):
        self.name =  name


class ModelRel:
    def __init__(self, model, to_field):
        self.to_field = to_field

        self.to = model
        self.limit_choices_to = {}
        self.model = model

    def get_related_field(self):
        return Field(self.to_field)



#==============================================================================
# ModelIdWidget
#==============================================================================
class ModelIdWidget(DynamicRawIDWidget):
    def __init__(self, admin_site, rel, attrs=None, using=None):
        self.to_field = rel.to_field
        super().__init__(rel, admin_site, attrs, using)

    def url_parameters(self):
        params = self.base_url_parameters()
        params.update({TO_FIELD_VAR: self.to_field})
        return params
