"""Transformation rules: change values between the two campus formats.

Every rule works in both directions. to_b gets the Campus A values and returns
the Campus B values. to_a does the opposite. A value that cannot be converted
raises RuleError, and the record is then rejected with a clear reason.
"""
import re
from datetime import date


class RuleError(Exception):
    pass


def is_blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def tidy(value):
    """Remove extra spaces from text."""
    return " ".join(value.split()) if isinstance(value, str) else value


class Copy:
    """Same value in both campuses."""

    def __init__(self, params=None):
        self.params = params or {}

    def to_b(self, values):
        return [tidy(value) for value in values]

    def to_a(self, values):
        return self.to_b(values)


class Name(Copy):
    """first_name + last_name <-> full_name"""

    def to_b(self, values):
        return [tidy(" ".join(value or "" for value in values))]

    def to_a(self, values):
        first, _, last = tidy(values[0]).partition(" ")
        return [first, last]


class Email(Copy):
    def to_b(self, values):
        email = str(values[0]).strip().lower()
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise RuleError("The email is not valid.")
        return [email]


class Date(Copy):
    """DD/MM/YYYY <-> YYYY-MM-DD"""

    @staticmethod
    def _date(year, month, day):
        try:
            result = date(int(year), int(month), int(day))
        except ValueError:
            raise RuleError("This date does not exist.") from None
        if not 1900 <= result.year <= date.today().year:
            raise RuleError("The year is not possible for a birth date.")
        return result

    def to_b(self, values):
        match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(values[0]).strip())
        if not match:
            raise RuleError("The date must be DD/MM/YYYY.")
        day, month, year = match.groups()
        return [self._date(year, month, day).strftime("%Y-%m-%d")]

    def to_a(self, values):
        match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", str(values[0]).strip())
        if not match:
            raise RuleError("The date must be YYYY-MM-DD.")
        return [self._date(*match.groups()).strftime("%d/%m/%Y")]


class Phone(Copy):
    """03-123456 <-> +961 3 123456 (Lebanese numbers)"""

    @staticmethod
    def _parts(value):
        text = str(value).strip()
        digits = re.sub(r"[\s\-/().+]", "", text)
        if digits.isdigit():
            digits = re.sub(r"^(00961|961)", "", digits)
            digits = digits.removeprefix("0")
            if len(digits) in (7, 8):
                return digits[:-6], digits[-6:]
        raise RuleError("The phone number must be a Lebanese number with 7 or 8 digits.")

    def to_b(self, values):
        area, number = self._parts(values[0])
        return [f"+961 {area} {number}"]

    def to_a(self, values):
        area, number = self._parts(values[0])
        return [f"{area.zfill(2)}-{number}"]


class Grade(Copy):
    """3.7 <-> A- . The scale is saved in field_mapping."""

    def to_b(self, values):
        for letter, points in self.params["scale"].items():
            try:
                if abs(float(values[0]) - points) < 0.001:
                    return [letter]
            except (TypeError, ValueError):
                break
        raise RuleError("This number is not on the grade scale.")

    def to_a(self, values):
        letter = str(values[0]).strip().upper()
        if letter not in self.params["scale"]:
            raise RuleError("This letter is not on the grade scale.")
        return [self.params["scale"][letter]]


class Code(Copy):
    """CS <-> CMPS. The list is saved in field_mapping. Other codes stay the same."""

    def to_b(self, values):
        code = str(values[0]).strip().upper()
        return [self.params["codes"].get(code, code)]

    def to_a(self, values):
        code = str(values[0]).strip().upper()
        back = {b: a for a, b in self.params["codes"].items()}
        return [back.get(code, code)]


class Number(Copy):
    def to_b(self, values):
        try:
            number = int(values[0])
        except (TypeError, ValueError):
            raise RuleError("This must be a whole number.") from None
        if not 0 <= number <= 30:
            raise RuleError("This number must be between 0 and 30.")
        return [number]


class Reference(Copy):
    """The ID of another record. The sync engine changes it with record_link."""


RULES = {
    "copy": Copy,
    "name": Name,
    "email": Email,
    "date": Date,
    "phone": Phone,
    "grade": Grade,
    "code": Code,
    "number": Number,
    "reference": Reference,
}
