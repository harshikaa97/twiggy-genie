from collections import Counter


def summarize(restaurants, dishes, allergens):
    tagged = {row["dish_id"] for row in allergens}
    return {
        "restaurants": len(restaurants),
        "dishes": len(dishes),
        "allergen_relationships": len(allergens),
        "cities": Counter(row["city"] for row in restaurants),
        "diet": Counter(row["veg_type"] for row in dishes),
        "closed": sum(row["is_open"] is False for row in restaurants),
        "jain_friendly": sum(row["jain_friendly"] is True for row in dishes),
        "empty_allergens": sum(row["id"] not in tagged for row in dishes),
        "allergens": Counter(row["allergen"] for row in allergens),
    }
