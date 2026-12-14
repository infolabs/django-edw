
from django.db.models import BigIntegerField
from django.db.models.expressions import Func, OuterRef, ResolvedOuterRef, Subquery


class ToSeconds(Func):
    """
    ENG: SQLite & MYSQL function to force a date time subtraction to come out correctly.
    This just returns the expression on every other database backend.
    RUS: Выполняет корректное отображение даты для запросов к базам данных SQLite и MySQL.
    """
    function = ''
    template = "%(expressions)s"

    def __init__(self, expression, **extra):
        extra.setdefault('output_field', BigIntegerField())
        self.__expression = expression
        super().__init__(expression, **extra)

    def as_sqlite(self, compiler, connection):
        """
        ENG: Convert julian day to seconds as used by Django DurationField.
        RUS: Конвертирует юлианский день в секунды и возвращает дату, преобразованную 
        для выполнения запроса к базе данных SQLite.
        """
        self.function = 'julianday'
        self.template = "coalesce(%(function)s(%(expressions)s),julianday('now'))*24*60*60"
        return super().as_sql(compiler, connection)

    def as_mysql(self, compiler, connection):
        """
        ENG: Return the date or datetime argument converted to seconds since Year 0.
        RUS: Возвращает аргумент date или datetime, преобразованный в секунды с года 0 
        для выполнения запроса к базе данных MySQL.
        """
        self.function = 'TO_SECONDS'
        self.template = '%(function)s(%(expressions)s)'
        return super().as_sql(compiler, connection)

    def as_postgresql(self, compiler, connection):
        self.function = 'epoch'
        self.template = 'EXTRACT(%(function)s FROM %(expressions)s)'
        return super().as_sql(compiler, connection)


class Sin(Func):
    """
    ENG: Return the sine of a number.
    RUS: Возвращает синус числа.
    """
    function = 'SIN'


class Cos(Func):
    """
    ENG: Return the cosine of a number.
    RUS: Возвращает косинус числа.
    """
    function = 'COS'


class Acos(Func):
    """
    ENG: Return the arc cosine of a number.
    RUS: Возвращает арккосинус числа.
    """
    function = 'ACOS'


class Ln(Func):
    """
    ENG: Return the Natural Logarithm of a Number.
    RUS: Возвращает натуральный логарифм числа.
    """
    function = 'LN'


class Power(Func):
    """
    ENG: Returns the value of a number raised to the power of another number.
    RUS: Возвращает число возведенное в степень.
    """
    function = 'POWER'


class Radians(Func):
    """
    ENG: Converts a value from degrees to radians.
    RUS: Преобразовывает значение из градусов в радианы.
    """
    function = 'RADIANS'


class CharLength(Func):
    """
    ENG: Return the length (how many characters are there) of a given string.
    RUS: Возвращает длину (количество символов) указанной строки.
    """
    function = 'CHAR_LENGTH'


class Position(Func):
    """
    ENG: Return the position of the first occurrence of a substring in a string.
    RUS: Возвращает местоположение подстроки в строке.
    """
    function = 'POSITION'
    arg_joiner = ' IN '


class SubstrJoiner(str):

    def join(self, s):
        """
        RUS: Извлекает подстроку из строки и соединяет ее с текстом.
        """
        return str(s[0]) + " FROM " + str(s[1]) + " FOR " + str(s[2])


class Substring(Func):
    """
    ENG: Extracts a substring from a string (starting at any position).
    RUS: Извлекает подстроку из строки (начиная с любой позиции).
    """
    function = 'SUBSTRING'
    arg_joiner = SubstrJoiner()


class Cast(Func):
    """
    ENG: Converts a value (of any type) into the specified datatype.
    RUS: Преобразует значение (любого типа) в указанный тип данных.
    """
    function = 'CAST'
    arg_joiner = ' AS '


class Decimal(Func):
    """
    ENG: Function for working with decimal data types with high accuracy.
    RUS: Функция для  работы с десятичным типом данных с высокой точностью.
    Определяет число знаков после запятой.
    """
    function = 'Decimal'


__all__ = (
    'ToSeconds',
    'Sin',
    'Cos',
    'Acos',
    'Ln',
    'Power',
    'Radians',
    'CharLength',
    'Position',
    'SubstrJoiner',
    'Substring',
    'Cast',
    'Decimal',
    'ResolvedOuterRef',
    'OuterRef',
    'Subquery',
)
