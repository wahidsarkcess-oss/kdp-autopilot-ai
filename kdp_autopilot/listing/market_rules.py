"""Point-in-time KDP royalty and print-cost assumptions for the Amazon.com defaults.

These estimates are not a live KDP feed. Review the source pages and update
this file when Amazon changes a rate or table. Saved listing profiles are
versioned separately and are not silently overwritten.
"""

LAST_VERIFIED = "2026-12-28"
SOURCE_URLS = {
    "ebook_price_and_royalty": "https://kdp.amazon.com/en_US/help/topic/G200634560",
    "ebook_royalty_calculation": "https://kdp.amazon.com/en_US/help/topic/G200644210",
    "paperback_royalty": "https://kdp.amazon.com/en_US/help/topic/G201834330",
    "paperback_print_cost": "https://kdp.amazon.com/en_US/help/topic/G201834340",
}

# Amazon.com USD values.
KINDLE = {
    "minimum_price": 0.99,
    "maximum_price": 200.00,
    "royalty_70_minimum_price": 2.99,
    "royalty_70_maximum_price": 12.99,
    "royalty_70_rate": 0.70,
    "royalty_35_rate": 0.35,
    "delivery_cost_per_mb": 0.15,
}

PAPERBACK = {
    "maximum_price": 250.00,
    "royalty_rate": 0.60,
    "low_price_threshold": 9.99,
    "low_price_rate": 0.50,
}

# ``large_*`` are KDP's costs for a large trim size: wider than 6.12 inches or taller than 9 inches, such as 8.5 x 11.
PRINT_COSTS = {
    "BW_WHITE": {"short_max_pages": 110, "short_fixed": 2.30, "long_fixed": 1.00, "long_per_page": 0.012,
                 "large_short_fixed": 2.84, "large_long_per_page": 0.017},
    "BW_CREAM": {"short_max_pages": 110, "short_fixed": 2.30, "long_fixed": 1.00, "long_per_page": 0.012,
                 "large_short_fixed": 2.84, "large_long_per_page": 0.017},
    "STANDARD_COLOR_WHITE": {"short_max_pages": 0, "short_fixed": 0.0, "long_fixed": 1.00, "long_per_page": 0.0255,
                             "large_short_fixed": 0.0, "large_long_per_page": 0.0402},
    "PREMIUM_COLOR_WHITE": {"short_max_pages": 40, "short_fixed": 3.60, "long_fixed": 1.00, "long_per_page": 0.065,
                            "large_short_fixed": 4.20, "large_long_per_page": 0.08},
}
