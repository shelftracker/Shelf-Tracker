"""
Shelf Tracker - shared.py
Small helpers used by BOTH scraper.py and app.py:
  - which aisle-style group a product belongs to
  - how to build a product's photo address
  - how to show a price in pence as text
"""
import re

# Order the groups are shown on the website
GROUP_ORDER = [
    "Toys & Games",
    "Kids' Stationery & Crafts",
    "Pets",
    "Food & Drink",
    "Furniture",
    "Home & Kitchen",
    "Other",
]

GROUP_EMOJI = {
    "Toys & Games": "🧸",
    "Kids' Stationery & Crafts": "✏️",
    "Pets": "🐶",
    "Food & Drink": "🍫",
    "Furniture": "🛋️",
    "Home & Kitchen": "🏠",
    "Other": "📦",
}

# Lower number = the scraper collects photos and prices for these first
GROUP_PRIORITY = {
    "Toys & Games": 0,
    "Kids' Stationery & Crafts": 1,
    "Furniture": 2,
    "Pets": 3,
    "Food & Drink": 4,
    "Home & Kitchen": 5,
    "Other": 6,
}


def _pattern(words):
    """Match whole words, allowing a plural (dog -> dogs)."""
    return r"\b(?:" + "|".join(words) + r")(?:s|es)?\b"


# ---------------------------------------------------------------------------
# WORD LISTS - you can add words to any list below.
# The FIRST group that matches wins, in this order:
# Pets, Stationery, Home, Furniture, Food, Toys. Nothing matches -> Other.
# ---------------------------------------------------------------------------
_PETS = [
    "dog", "cat", "puppy", "puppies", "kitten", "pet", "hamster", "rabbit",
    "budgie", "parrot", "guinea pig", "bird seed", "bird feeder", "wild bird",
    "fish food", "aquarium", "fish tank", "litter", "catnip", "kennel", "flea",
]

_STATIONERY = [
    "pencil", "pen", "crayon", "marker", "felt tip", "highlighter", "notebook",
    "notepad", "sticker", "stationery", "ruler", "eraser", "sharpener", "glue",
    "scissor", "colouring", "coloring", "sketch", "journal", "diary", "craft",
    "glitter", "art set", "paint set", "stamp", "stapler",
]

_HOME = [
    "lamp", "night light", "fairy light", "cushion", "throw", "rug", "curtain",
    "towel", "mug", "cup", "plate", "bowl", "glass", "candle", "photo frame",
    "picture frame", "vase", "duvet", "pillow", "bedding", "bed sheet",
    "fitted sheet", "cookware", "saucepan", "frying pan", "bin", "basket",
    "hanger", "mirror", "clock", "kettle", "toaster", "mop", "bottle",
    "doormat", "shower", "soap", "cleaner", "detergent", "laundry",
    "wallpaper", "tool", "battery", "charger", "cable", "plant", "planter",
    "storage box", "tub", "tray", "airer", "ironing", "bubble bath",
    "table cloth", "tablecloth", "table runner", "table mat", "table lamp",
]

_FURNITURE = [
    "sofa", "sofabed", "chair", "armchair", "table", "desk", "wardrobe",
    "bookcase", "bookshelf", "shelf", "shelves", "shelving", "drawer",
    "chest of drawers", "bed frame", "single bed", "double bed", "bunk bed",
    "mattress", "ottoman", "stool", "cabinet", "sideboard", "bench", "bedside",
    "dressing table", "tv unit", "tv stand", "storage unit", "shoe rack",
    "bean bag", "beanbag", "headboard", "wall shelf",
]

_FOOD = [
    "chocolate", "sweet", "candy", "biscuit", "crisp", "snack", "drink",
    "juice", "squash", "cola", "tea", "coffee", "sauce", "pasta", "rice",
    "cereal", "gum", "mint", "jelly", "cake", "cookie", "popcorn", "slush",
    "soup", "noodle", "bean", "jam", "honey", "peanut", "sherbet", "lolly",
    "marshmallow",
]
# Weights like 250ml or 100g also point to food and drink
_WEIGHT = r"\d\s?(?:g|kg|ml|cl|ltr|litre)s?\b"

_TOYS = [
    "toy", "doll", "lego", "puzzle", "game", "plush", "teddy", "figure",
    "playset", "play set", "slime", "squishy", "scooter", "ride on", "nerf",
    "barbie", "hot wheels", "pokemon", "bluey", "paw patrol", "peppa",
    "disney", "marvel", "spiderman", "spider-man", "stitch", "minecraft",
    "fidget", "jigsaw", "kite", "bubble", "balloon", "football", "trampoline",
    "remote control", "building block", "play", "dinosaur", "unicorn",
    "pop it", "water gun", "dress up", "costume",
]

_RULES = [
    ("Pets", re.compile(_pattern(_PETS), re.I)),
    ("Kids' Stationery & Crafts", re.compile(_pattern(_STATIONERY), re.I)),
    ("Home & Kitchen", re.compile(_pattern(_HOME), re.I)),
    ("Furniture", re.compile(_pattern(_FURNITURE), re.I)),
    ("Food & Drink", re.compile(_pattern(_FOOD) + "|" + _WEIGHT, re.I)),
    ("Toys & Games", re.compile(_pattern(_TOYS), re.I)),
]


def classify(title):
    """Return the group name for a product title."""
    text = title or ""
    for group, rx in _RULES:
        if rx.search(text):
            return group
    return "Other"


def format_pence(pence):
    """435 -> '£4.35', 20 -> '20p', None -> ''."""
    if pence is None:
        return ""
    if pence < 100:
        return f"{pence}p"
    return f"£{pence / 100:.2f}"


def guess_image(url_or_path):
    """
    Work out a product's photo address from its page address.
    .../products/disney-stitch-fabric-storage-unit-423603
      -> https://cdn.bmstores.co.uk/images/hpcProductImage/imgFull/423603-disney-stitch-fabric-storage-unit.jpg
    Returns "" if the address does not look right.
    """
    if not url_or_path:
        return ""
    path = re.sub(r"^https?://[^/]+", "", str(url_or_path))
    path = path.split("?")[0].split("#")[0].rstrip("/")
    slug = path.split("/")[-1]
    match = re.match(r"^(.+)-(\d{5,8})$", slug)
    if not match:
        return ""
    name, code = match.group(1), match.group(2)
    return f"https://cdn.bmstores.co.uk/images/hpcProductImage/imgFull/{code}-{name}.jpg"
