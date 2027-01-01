import pytest

from tablecall.menu import Menu, NoSize, NotOnMenu


@pytest.fixture
def menu(restaurant) -> Menu:
    return restaurant.menu


@pytest.mark.parametrize(
    ("text", "words", "cost"),
    [
        ("Chicken Kottu, large", "1 large Chicken Kottu", 195_000),
        ("2 x Chicken Kottu, large, less spicy", "2 large Chicken Kottu, less spicy", 390_000),
        ("2 large chicken kottu", "2 large Chicken Kottu", 390_000),
        ("3x Samosas", "3 Vegetable Samosa", 135_000),
        ("1 \u00d7 veg kottu (regular)", "1 regular Vegetable Kottu", 115_000),
        ("a watalapam", "1 Watalappan", 65_000),
        ("2 Chips", "2 French Fries", 150_000),
        ("Fish and chips, no salt", "1 Fish and Chips, no salt", 195_000),
        ("Ice Cream, two mango, one vanilla", "1 Ice Cream, two mango, one vanilla", 50_000),
    ],
)
def test_a_line_is_read_from_the_words_of_the_model(menu, text, words, cost):
    line = menu.line(text)
    assert (str(line), line.cost) == (words, cost)


def test_a_dish_that_could_be_several_is_never_guessed(menu):
    with pytest.raises(NotOnMenu) as error:
        menu.find("kottu")
    assert [item.name for item in error.value.options] == [
        "Chicken Kottu",
        "Vegetable Kottu",
        "Cheese Kottu",
    ]
    with pytest.raises(NotOnMenu) as error:
        menu.find("pizza")
    assert error.value.options == []


@pytest.mark.parametrize("text", ["", " ", ",", "2 x", "4"])
def test_nothing_is_not_a_dish(menu, text):
    with pytest.raises(NotOnMenu):
        menu.line(text)


def test_a_size_is_asked_for_and_never_invented(menu):
    with pytest.raises(NoSize, match="Chicken Kottu"):
        menu.line("2 x Chicken Kottu")
    # "huge" is no size of it, so it stays a wish, and the size is still open.
    with pytest.raises(NoSize):
        menu.line("Chicken Kottu, huge")


@pytest.mark.parametrize(
    "item",
    [
        {"id": "a", "name": "A"},
        {"id": "a", "name": "A", "price": 1, "sizes": {"big": 2}},
        {"id": "a", "name": "A", "price": "1.005"},
        {"id": "a", "name": "A", "price": -1},
        {"id": "a", "name": "A, with B", "price": 1},
    ],
)
def test_mistakes_in_the_menu_are_refused(item):
    with pytest.raises(ValueError, match="categories"):
        Menu.model_validate({"categories": [{"name": "All", "items": [item]}]})


def test_a_dish_cannot_be_on_the_menu_twice():
    items = [{"id": "a", "name": "Tea", "price": 1}, {"id": "b", "name": "tea", "price": 2}]
    with pytest.raises(ValueError, match="twice"):
        Menu.model_validate({"categories": [{"name": "All", "items": items}]})
