from django.core import exceptions, validators
from django.db import models
from django.utils.text import capfirst

from edw.admin.notification.forms import MultiSelectFormField


BLANK_CHOICE_DASH = [("", "---------")]


class MSFList(list):

    def __init__(self, choices, *args, **kwargs):
        self.choices = choices
        super().__init__(*args, **kwargs)

    def __str__(self):
        msg_list = [
            self.choices.get(int(i)) if str(i).isdigit() else self.choices.get(i)
            for i in self
        ]
        return ', '.join(str(s) for s in msg_list)


class MaxValueMultiFieldValidator(validators.MaxLengthValidator):
    code = 'max_multifield_value'

    def clean(self, x):
        return len(','.join(str(v) for v in x))


class _MSFFlatchoices(list):
    """Prevents ``django.contrib.admin.utils.display_for_field`` from attempting
    to look up a ``list`` value inside ``dict(field.flatchoices)``."""

    def __bool__(self):
        return False


class MultiSelectField(models.CharField):
    """
    RUS: MultiSelect поле с динамическим choices
    dinamic_choices_model_attr = строка с наименованием функции модели возвращающей choices
    """

    def __init__(self, *args, **kwargs):
        self.dinamic_choices_model_attr = kwargs.pop('dinamic_choices_model_attr', None)
        super().__init__(*args, **kwargs)
        if self.max_length is not None:
            validator = MaxValueMultiFieldValidator(self.max_length)
            if self.validators and isinstance(self.validators[0], validators.MaxLengthValidator):
                self.validators[0] = validator
            else:
                self.validators.insert(0, validator)

    @property
    def flatchoices(self):
        return _MSFFlatchoices(super().flatchoices)

    def get_choices(self, include_blank=True, blank_choice=BLANK_CHOICE_DASH, limit_choices_to=None):
        """Returns choices with a default blank choices included, for use
        as SelectField choices for this field."""
        if self.dinamic_choices_model_attr and hasattr(self, 'model'):
            dinamic_choices = getattr(self.model, self.dinamic_choices_model_attr)
            self.choices = dinamic_choices()
        return self.choices

    def get_choices_default(self):
        return self.get_choices(include_blank=False)

    def get_choices_selected(self, arr_choices):
        if not arr_choices:
            return []
        named_groups = isinstance(arr_choices[0][1], (list, tuple))
        choices_selected = []
        if named_groups:
            for choice_group_selected in arr_choices:
                for choice_selected in choice_group_selected[1]:
                    choices_selected.append(str(choice_selected[0]))
        else:
            for choice_selected in arr_choices:
                choices_selected.append(str(choice_selected[0]))
        return choices_selected

    def value_to_string(self, obj):
        value = self.value_from_object(obj)
        return self.get_prep_value(value)

    def validate(self, value, model_instance):
        arr_choices = self.get_choices_selected(self.get_choices_default())
        for opt_select in value:
            if str(opt_select) not in arr_choices:
                raise exceptions.ValidationError(
                    self.error_messages['invalid_choice'] % {"value": value}
                )

    def get_default(self):
        default = super().get_default()
        if isinstance(default, int):
            default = str(default)
        return default

    def formfield(self, **kwargs):
        defaults = {
            'required': not self.blank,
            'label': capfirst(self.verbose_name),
            'help_text': self.help_text,
            'choices': self.get_choices(),
        }
        if self.has_default():
            defaults['initial'] = self.get_default()
        defaults.update(kwargs)
        return MultiSelectFormField(**defaults)

    def get_prep_value(self, value):
        if value is None:
            return ''
        if isinstance(value, str):
            return value
        return ",".join(map(str, value))

    def get_db_prep_value(self, value, connection, prepared=False):
        if not prepared and not isinstance(value, str):
            value = self.get_prep_value(value)
        return value

    def to_python(self, value):
        choices = dict(super().flatchoices)
        if value:
            if isinstance(value, MSFList):
                return value
            if isinstance(value, list):
                return MSFList(choices, value)
            if isinstance(value, str):
                value_list = [x.strip() for x in value.replace("，", ",").split(",") if x.strip()]
                return MSFList(choices, value_list)
            if isinstance(value, (set, tuple, dict)):
                return MSFList(choices, list(value))
        return MSFList(choices, [])

    def from_db_value(self, value, expression, connection):
        if value is None:
            return value
        return self.to_python(value)

    def contribute_to_class(self, cls, name):
        super().contribute_to_class(cls, name)
        if self.choices:
            def get_list(obj):
                choicedict = dict(super(MultiSelectField, self).flatchoices)
                display = []
                current = getattr(obj, name)
                if current:
                    for value in current:
                        item_display = choicedict.get(value, None)
                        if item_display is None:
                            try:
                                item_display = choicedict.get(int(value), value)
                            except (ValueError, TypeError):
                                item_display = value
                        display.append(str(item_display))
                return display

            def get_display(obj):
                return ", ".join(get_list(obj))
            get_display.short_description = self.verbose_name

            setattr(cls, f'get_{self.name}_list', get_list)
            setattr(cls, f'get_{self.name}_display', get_display)
