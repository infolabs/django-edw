

from edw.models.boundary import BaseBoundary


class Boundary(BaseBoundary):
    """
    ENG: Materialize many-to-many relation with boundary.
    RUS: Материализованная связь многие-ко многим с границами региона.
    """
    class Meta(BaseBoundary.Meta):
        """
        RUS: Метаданные класса Boundary.
        """
        abstract = False