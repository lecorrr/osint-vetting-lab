"""Person-name knowledge: given-name equivalents across languages and patronymics.

A Ukrainian, her Russian-language records and her English CV can spell one given name
three ways ("Олена", "Елена", "Helen"). Folding letters is not enough for those, so the
common equivalents are listed here. Patronymics are compared through the father's given
name they are built from, so "Миколайович" and "Николаевич" agree.
"""

from functools import cache

from vetlab.core.translit import skeleton

GIVEN_NAME_GROUPS: tuple[tuple[str, ...], ...] = (
    ("Олександр", "Александр", "Alexander", "Aleksandr", "Oleksandr", "Alexandr"),
    ("Олександра", "Александра", "Alexandra", "Oleksandra"),
    ("Олексій", "Алексей", "Aleksei", "Alexey", "Oleksii"),
    ("Андрій", "Андрей", "Andrew", "Andrei", "Andrey", "Andrii"),
    ("Анатолій", "Анатолий", "Anatolii", "Anatoly"),
    ("Артем", "Артём", "Artem", "Artyom"),
    ("Валерій", "Валерий", "Valerii", "Valery"),
    ("Василь", "Василий", "Vasyl", "Vasily", "Vasilii"),
    ("Віктор", "Виктор", "Victor", "Viktor"),
    ("Віталій", "Виталий", "Vitalii", "Vitaly"),
    ("Володимир", "Владимир", "Volodymyr", "Vladimir"),
    ("Геннадій", "Геннадий", "Hennadii", "Gennady"),
    ("Григорій", "Григорий", "Hryhorii", "Grigory", "Gregory"),
    ("Дмитро", "Дмитрий", "Dmytro", "Dmitry", "Dmitrii"),
    ("Євген", "Евгений", "Yevhen", "Evgeny", "Yevgeniy", "Eugene"),
    ("Ігор", "Игорь", "Ihor", "Igor"),
    ("Ілля", "Илья", "Illia", "Ilya"),
    ("Іван", "Иван", "Ivan"),
    ("Йосип", "Иосиф", "Yosyp", "Iosif", "Joseph"),
    ("Кирило", "Кирилл", "Kyrylo", "Kirill"),
    ("Костянтин", "Константин", "Kostiantyn", "Konstantin", "Constantine"),
    ("Леонід", "Леонид", "Leonid"),
    ("Микола", "Николай", "Mykola", "Nikolai", "Nikolay", "Nicholas"),
    ("Михайло", "Михаил", "Mykhailo", "Mikhail", "Michael"),
    ("Олег", "Oleh", "Oleg"),
    ("Павло", "Павел", "Pavlo", "Pavel", "Paul"),
    ("Петро", "Пётр", "Петр", "Petro", "Pyotr", "Peter"),
    ("Семен", "Семён", "Semen", "Semyon"),
    ("Сергій", "Сергей", "Serhii", "Serhiy", "Sergei", "Sergey"),
    ("Федір", "Фёдор", "Федор", "Fedir", "Fyodor"),
    ("Юрій", "Юрий", "Yurii", "Yuri", "Yury"),
    ("Яків", "Яков", "Yakiv", "Yakov", "Jacob"),
    ("Анастасія", "Анастасия", "Anastasiia", "Anastasia"),
    ("Анна", "Ганна", "Anna", "Hanna"),
    ("Вікторія", "Виктория", "Viktoriia", "Victoria"),
    ("Віра", "Вера", "Vira", "Vera"),
    ("Вероніка", "Вероника", "Veronika", "Veronica"),
    ("Галина", "Halyna", "Galina"),
    ("Дарія", "Дарья", "Dariia", "Darya", "Daria"),
    ("Олена", "Елена", "Olena", "Elena", "Yelena", "Helen"),
    ("Катерина", "Екатерина", "Kateryna", "Ekaterina", "Catherine"),
    ("Ірина", "Ирина", "Iryna", "Irina"),
    ("Юлія", "Юлия", "Yuliia", "Yulia", "Julia"),
    ("Людмила", "Liudmyla", "Lyudmila"),
    ("Марина", "Maryna", "Marina"),
    ("Марія", "Мария", "Mariia", "Maria"),
    ("Надія", "Надежда", "Nadiia", "Nadezhda"),
    ("Наталія", "Наталья", "Nataliia", "Natalia"),
    ("Олеся", "Алеся", "Olesia", "Alesya"),
    ("Ольга", "Olha", "Olga"),
    ("Світлана", "Светлана", "Svitlana", "Svetlana"),
    ("Софія", "София", "Sofiia", "Sofia", "Sophia"),
    ("Тетяна", "Татьяна", "Tetiana", "Tatiana"),
    ("Христина", "Кристина", "Khrystyna", "Kristina", "Christina"),
    ("Любов", "Любовь", "Liubov", "Lyubov"),
)

# Endings of a patronymic in folded form, longest first: "-ович", "-евич", "-івна",
# "-овна", "-евна", "-ична", "-инична".
_PATRONYMIC_SUFFIXES = ("inicna", "icna", "ovic", "evic", "ivna", "ovna", "evna")
_VOWELS = "aeiou"


@cache
def _given_name_index() -> dict[str, int]:
    index: dict[str, int] = {}
    for number, group in enumerate(GIVEN_NAME_GROUPS):
        for name in group:
            index.setdefault(skeleton(name), number)
    return index


@cache
def _father_stem_index() -> dict[str, int]:
    """Each given name's folded form without its final vowels: what patronymics start with."""
    index: dict[str, int] = {}
    for number, group in enumerate(GIVEN_NAME_GROUPS):
        for name in group:
            stem = skeleton(name).rstrip(_VOWELS)
            if len(stem) >= 3:
                index.setdefault(stem, number)
    return index


# The functions below take folded tokens (from `skeleton_tokens`), since folding a
# folded token again is not guaranteed to give the same token.


def given_name_group(folded: str) -> int | None:
    """The equivalence group of a folded given name, or None when it is not listed."""
    return _given_name_index().get(folded)


def is_patronymic(folded: str) -> bool:
    return len(folded) > 5 and folded.endswith(_PATRONYMIC_SUFFIXES)


def father_stem(folded: str) -> str:
    """The father's-name stem of a folded patronymic: "Андрійович" and "Андреевич" give "andr"."""
    for suffix in _PATRONYMIC_SUFFIXES:
        if folded.endswith(suffix):
            folded = folded[: -len(suffix)]
            break
    return folded.rstrip(_VOWELS)


def father_group(folded: str) -> int | None:
    return _father_stem_index().get(father_stem(folded))
