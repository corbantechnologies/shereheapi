"""Fixed lists that buyers browse by. Organizers pick from these when creating an event."""

CATEGORIES = [
    "Music",
    "Church & Gospel",
    "Comedy",
    "Sports & Fitness",
    "Business & Tech",
    "Campus",
    "Family & Kids",
    "Festivals",
    "Arts & Culture",
    "Food & Drink",
    "Nightlife",
    "Other",
]

TOWNS = [
    "Nairobi",
    "Mombasa",
    "Kisumu",
    "Nakuru",
    "Eldoret",
    "Thika",
    "Machakos",
    "Nyeri",
    "Naivasha",
    "Nanyuki",
    "Kisii",
    "Kitale",
    "Malindi",
    "Diani",
    "Kakamega",
    "Meru",
    "Embu",
    "Kericho",
    "Lamu",
    "Online",
    "Other",
]

# Old free-text categories mapped onto the fixed list.
LEGACY_CATEGORY_MAP = {
    "music & concerts": "Music",
    "concerts": "Music",
    "music": "Music",
    "festivals": "Festivals",
    "festival": "Festivals",
    "tech & business": "Business & Tech",
    "business": "Business & Tech",
    "tech": "Business & Tech",
    "comedy": "Comedy",
    "sports": "Sports & Fitness",
    "church": "Church & Gospel",
    "gospel": "Church & Gospel",
    "arts": "Arts & Culture",
    "food": "Food & Drink",
}


def normalise_category(value):
    if not value:
        return "Other"
    if value in CATEGORIES:
        return value
    return LEGACY_CATEGORY_MAP.get(str(value).strip().lower(), "Other")


def guess_town(venue):
    """Best guess of the town from a free-text venue, for events made before towns existed."""
    text = (venue or "").lower()
    for town in TOWNS:
        if town.lower() in text:
            return town
    return ""
